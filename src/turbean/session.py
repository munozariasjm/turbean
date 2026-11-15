from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from typing import Protocol, TypeVar

from turbean.config import Config
from turbean.driver import Driver, Fault, Intervention

T = TypeVar("T")


class StopSignal(Protocol):
    def is_set(self) -> bool: ...


class Stopped(Exception):
    pass


class Session:
    def __init__(self, driver: Driver, config: Config, stop: StopSignal | None):
        self.driver = driver
        self.config = config
        self.stop = stop
        self.ids = config.ids
        self.rates = {p.id: p.rate_per_s for p in config.parameters}
        self.expected: dict[str, float] = {}

    def attempt(self, call: Callable[..., T], *args: object) -> T:
        safety = self.config.safety
        for attempt in range(safety.retries):
            try:
                return call(*args)
            except (Intervention, Stopped):
                raise
            except Exception:
                self.driver.sleep(safety.retry_backoff_s * (attempt + 1))
        return call(*args)

    def start(self) -> dict[str, float]:
        setpoints = self.attempt(self.driver.read_setpoints, self.ids)
        missing = sorted(set(self.ids) - set(setpoints))
        if missing:
            raise Fault(f"driver returned no setpoint for {missing}")
        self.expected = {i: float(setpoints[i]) for i in self.ids}
        return dict(self.expected)

    def halt_if_stopped(self, restoring: bool) -> None:
        if not restoring and self.stop is not None and self.stop.is_set():
            raise Stopped()

    def guard(self, restoring: bool = False) -> None:
        self.halt_if_stopped(restoring)
        self.attempt(self.driver.check, self.ids)
        actual = self.attempt(self.driver.read_setpoints, self.ids)
        tolerance = self.config.safety.setpoint_tolerance
        for i, value in self.expected.items():
            if not abs(actual[i] - value) <= tolerance:
                raise Intervention(f"{i}: setpoint is {actual[i]}, turbean wrote {value}")

    def wait(self, seconds: float, restoring: bool = False) -> None:
        end = self.driver.now() + seconds
        while (remaining := end - self.driver.now()) > 0:
            self.halt_if_stopped(restoring)
            self.driver.sleep(min(self.config.settle.poll_s, remaining))

    def apply(self, setpoints: Mapping[str, float], restoring: bool = False) -> float:
        started = self.driver.now()
        self.guard(restoring)
        changed = {i: v for i, v in setpoints.items() if v != self.expected[i]}
        if changed:
            ramp_s = max(abs(v - self.expected[i]) / self.rates[i] for i, v in changed.items())
            self.driver.write_setpoints(changed)
            self.expected.update(changed)
            self.wait(ramp_s, restoring)
        self.confirm(restoring)
        self.wait(self.config.settle.dwell_s, restoring)
        return self.driver.now() - started

    def confirm(self, restoring: bool = False) -> None:
        settle = self.config.settle
        deadline = self.driver.now() + settle.timeout_s
        while True:
            self.guard(restoring)
            readback = self.attempt(self.driver.read_readback, self.ids)
            if readback is None:
                return
            unsettled = [
                i for i in self.ids if not abs(readback[i] - self.expected[i]) <= settle.tolerance
            ]
            if not unsettled:
                return
            if self.driver.now() >= deadline:
                raise Fault(
                    f"readback not within {settle.tolerance} of setpoints after "
                    f"{settle.timeout_s} s: {unsettled}"
                )
            self.wait(settle.poll_s, restoring)

    def measure(self) -> list[float]:
        n = self.config.objective.samples
        samples = self.attempt(self.driver.measure, n)
        if len(samples) != n or not all(math.isfinite(s) for s in samples):
            raise Fault(f"driver returned {len(samples)} samples, not {n} finite ones")
        self.guard()
        return [float(s) for s in samples]
