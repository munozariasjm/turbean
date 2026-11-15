from __future__ import annotations

import math
import statistics
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from turbean.config import Config, ConfigError, ObjectiveSettings
from turbean.driver import Driver, Fault, Intervention
from turbean.optimizer import Optimizer
from turbean.recording import Recorder, read_run
from turbean.session import Session, Stopped, StopSignal

Observer = Callable[[dict[str, Any]], None]


class Collapsed(Exception):
    pass


@dataclass(frozen=True)
class Outcome:
    reason: str
    error: str | None
    run_dir: Path
    evaluations: int
    best_value: float | None
    best_setpoints: dict[str, float]
    restored: dict[str, float] | None
    restore_error: str | None

    def as_dict(self) -> dict[str, Any]:
        return {**vars(self), "run_dir": str(self.run_dir)}


def aggregate(samples: Sequence[float], objective: ObjectiveSettings) -> float:
    if objective.aggregate == "mean":
        return statistics.fmean(samples)
    value = samples[0]
    for sample in samples[1:]:
        value += objective.ema_alpha * (sample - value)
    return value


def standard_error(samples: Sequence[float]) -> float:
    return statistics.stdev(samples) / math.sqrt(len(samples)) if len(samples) > 1 else 0.0


class Tuner:
    def __init__(
        self,
        config: Config,
        driver: Driver,
        intent: str = "",
        seed_from: Path | None = None,
        stop: StopSignal | None = None,
        observers: Sequence[Observer] = (),
    ):
        self.config = config
        self.driver = driver
        self.intent = intent
        self.seed_from = seed_from
        self.observers = tuple(observers)
        self.session = Session(driver, config, stop)
        self.recorder = Recorder(config.output_dir)
        self.sign = 1.0 if config.objective.direction == "maximize" else -1.0
        self.initial: dict[str, float] = {}
        self.pinned: dict[str, float] = {}
        self.optimizer: Optimizer | None = None
        self.design: list[dict[str, float]] = []
        self.evaluations = 0
        self.baseline: float | None = None
        self.recent = deque(maxlen=config.safety.collapse_samples)
        self.started_at = 0.0

    @property
    def best_value(self) -> float | None:
        if self.optimizer is None or self.optimizer.best_value is None:
            return None
        return self.sign * self.optimizer.best_value

    @property
    def best_setpoints(self) -> dict[str, float]:
        if self.optimizer is None:
            return dict(self.initial)
        return {**self.initial, **self.optimizer.best_setpoints, **self.pinned}

    def run(self) -> Outcome:
        reason, error, prepared = "finished", None, False
        self.driver.connect()
        try:
            self.started_at = self.driver.now()
            self.initial = self.session.start()
            if self.config.safety.preflight:
                self.preflight()
            prepared = True
            self.prepare()
            self.loop()
        except (Stopped, KeyboardInterrupt):
            reason = "stopped"
        except Collapsed as exc:
            reason, error = "collapsed", str(exc)
        except Intervention as exc:
            reason, error = "intervention", str(exc)
        except Exception as exc:
            reason, error = "fault", f"{type(exc).__name__}: {exc}"
        target = self.restore_target(reason) if prepared else None
        restore_error = None
        if target is not None:
            try:
                self.session.apply(target, restoring=True)
            except Exception as exc:
                restore_error = f"{type(exc).__name__}: {exc}"
        outcome = Outcome(
            reason=reason,
            error=error,
            run_dir=self.recorder.run_dir,
            evaluations=self.evaluations,
            best_value=self.best_value,
            best_setpoints=self.best_setpoints,
            restored=target if target is not None and restore_error is None else None,
            restore_error=restore_error,
        )
        self.recorder.write("outcome.json", outcome.as_dict())
        self.driver.disconnect()
        return outcome

    def preflight(self) -> None:
        self.session.guard()
        self.session.confirm()
        floor = self.config.safety.objective_floor
        if floor is None:
            return
        value = aggregate(self.session.measure(), self.config.objective)
        if value < floor:
            raise Fault(f"preflight: objective {value} is below objective_floor {floor}")

    def prepare(self) -> None:
        config = self.config
        start = {p.id: p.start for p in config.parameters if p.start is not None}
        current = {**self.initial, **start}
        for p in config.free:
            if not p.lower <= current[p.id] <= p.upper:
                raise ConfigError(
                    f"parameter {p.id!r}: starting value {current[p.id]} is outside "
                    f"[{p.lower}, {p.upper}]; give it a start value"
                )
        self.pinned = {p.id: current[p.id] for p in config.parameters if p.pinned}
        if start:
            self.session.apply(start)
        objective = config.objective
        self.optimizer = Optimizer(
            config.free,
            current,
            config.optimizer,
            measure_s=config.settle.dwell_s + objective.samples * objective.sample_interval_s,
            seed=config.run.seed,
        )
        seeded = self.ingest(self.seed_from) if self.seed_from is not None else 0
        self.recorder.write(
            "run.json",
            {
                "run_id": self.recorder.run_id,
                "intent": self.intent,
                "initial": self.initial,
                "start": current,
                "seeded_from": str(self.seed_from) if self.seed_from else None,
                "seeded": seeded,
                "config": config.as_dict(),
            },
        )
        self.design = self.optimizer.initial_design(1 if seeded else config.run.initial_points)

    def ingest(self, run_dir: Path) -> int:
        metadata, records = read_run(run_dir)
        prior = metadata["config"]
        expected = [[p.id, p.lower, p.upper] for p in self.config.free]
        found = [[p["id"], p["lower"], p["upper"]] for p in prior["parameters"] if not p["pinned"]]
        if found != expected:
            raise ConfigError(f"cannot seed from {run_dir}: free parameters or bounds differ")
        if prior["objective"]["direction"] != self.config.objective.direction:
            raise ConfigError(f"cannot seed from {run_dir}: objective direction differs")
        for record in records:
            setpoints = {p.id: record["setpoints"][p.id] for p in self.config.free}
            self.optimizer.seed(setpoints, self.sign * record["value"])
            self.recorder.append({**record, "phase": "seed", "seed_source": metadata["run_id"]})
        return len(records)

    def loop(self) -> None:
        for _ in range(self.config.run.evaluations):
            if self.design:
                self.evaluate(self.design.pop(0), "init", 0.0)
            else:
                started = time.perf_counter()
                point = self.optimizer.suggest()
                self.evaluate(point, "bo", time.perf_counter() - started)

    def evaluate(self, point: dict[str, float], phase: str, model_s: float) -> None:
        started = self.driver.now()
        predicted_settle_s = self.optimizer.settle_s(point)
        setpoints = {**point, **self.pinned}
        settle_s = self.session.apply(setpoints)
        samples = self.session.measure()
        value = aggregate(samples, self.config.objective)
        improved = self.optimizer.observe(point, self.sign * value)
        self.evaluations += 1
        record = {
            "index": self.evaluations,
            "phase": phase,
            "setpoints": setpoints,
            "value": value,
            "standard_error": standard_error(samples),
            "samples": samples,
            "improved": improved,
            "best_value": self.best_value,
            "model_s": model_s,
            "predicted_settle_s": predicted_settle_s,
            "settle_s": settle_s,
            "duration_s": self.driver.now() - started,
            "elapsed_s": self.driver.now() - self.started_at,
            "trust_region": self.optimizer.trust_region.snapshot(),
        }
        self.recorder.append(record)
        if improved:
            self.recorder.write("best.json", record)
        for observer in self.observers:
            observer(record)
        self.watch_collapse(samples, value)

    def watch_collapse(self, samples: Sequence[float], value: float) -> None:
        fraction = self.config.safety.collapse_fraction
        if fraction is None:
            return
        if self.baseline is None:
            self.baseline = value
        self.recent.extend(samples)
        threshold = fraction * self.baseline
        if len(self.recent) == self.recent.maxlen and all(s < threshold for s in self.recent):
            raise Collapsed(
                f"last {len(self.recent)} samples below {fraction} x start value {self.baseline}"
            )

    def restore_target(self, reason: str) -> dict[str, float] | None:
        safety = self.config.safety
        if safety.restore == "leave" or reason == "intervention":
            return None
        if reason == "fault" and not safety.restore_on_fault:
            return None
        if safety.restore == "initial":
            return dict(self.initial)
        return self.best_setpoints
