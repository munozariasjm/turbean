from __future__ import annotations

import math
from collections.abc import Callable

from turbean.config import Config
from turbean.driver import Driver
from turbean.tuner import aggregate, standard_error

TIMING_MISMATCH = 0.5

Write = Callable[[str], None]


class Report:
    def __init__(self, write: Write):
        self.write = write
        self.problems: list[str] = []

    def ok(self, message: str) -> None:
        self.write(f"ok    {message}")

    def warn(self, message: str) -> None:
        self.write(f"warn  {message}")

    def fail(self, message: str) -> None:
        self.problems.append(message)
        self.write(f"FAIL  {message}")


def run_check(config: Config, driver: Driver, write: Write = print) -> bool:
    report = Report(write)
    connected = False
    try:
        driver.connect()
        connected = True
        report.ok("connect()")
        inspect(config, driver, report)
    except Exception as exc:
        report.fail(f"{type(exc).__name__}: {exc}")
    finally:
        if connected:
            try:
                driver.disconnect()
            except Exception as exc:
                report.fail(f"disconnect(): {type(exc).__name__}: {exc}")
    if report.problems:
        write(f"\n{len(report.problems)} problem(s); nothing was written to the apparatus")
    else:
        write("\nread-only check passed; nothing was written to the apparatus")
    return not report.problems


def inspect(config: Config, driver: Driver, report: Report) -> None:
    ids = config.ids
    driver.check(ids)
    report.ok("check(): apparatus healthy and not changed by anyone else")
    setpoints = driver.read_setpoints(ids)
    readback = driver.read_readback(ids)
    inspect_setpoints(config, setpoints, report)
    inspect_readback(config, setpoints, readback, report)
    inspect_measurement(config, driver, report)


def inspect_setpoints(config: Config, setpoints: dict[str, float], report: Report) -> None:
    missing = [i for i in config.ids if i not in setpoints]
    if missing:
        raise KeyError(f"read_setpoints() returned nothing for {missing}")
    for p in config.parameters:
        value = setpoints[p.id]
        role = "pinned" if p.pinned else "free"
        where = f"{p.name} [{p.id}] setpoint {value:.6g}, bounds [{p.lower:g}, {p.upper:g}], {role}"
        if not math.isfinite(value):
            report.fail(f"{where}: not a finite number")
        elif p.start is not None:
            report.ok(f"{where}; the run will first write start = {p.start:g}")
        elif not p.pinned and not p.lower <= value <= p.upper:
            report.fail(f"{where}: outside its bounds; widen them or give it a start value")
        else:
            report.ok(where)


def inspect_readback(
    config: Config, setpoints: dict[str, float], readback: dict[str, float] | None, report: Report
) -> None:
    if readback is None:
        report.warn("read_readback() returned None: settling relies on the predicted ramp time")
        return
    tolerance = config.settle.tolerance
    for p in config.parameters:
        where = f"{p.name} [{p.id}] readback"
        if p.id not in readback:
            report.fail(f"{where}: missing from read_readback()")
            continue
        value = readback[p.id]
        if math.isnan(value):
            report.fail(f"{where}: not fresh (nan) at rest; settling would time out")
            continue
        gap = abs(value - setpoints[p.id])
        message = f"{where} {value:.6g}, {gap:.3g} from the setpoint (tolerance {tolerance:g})"
        if gap <= tolerance:
            report.ok(message)
        else:
            report.fail(f"{message}: check units, sign and settle.tolerance")


def inspect_measurement(config: Config, driver: Driver, report: Report) -> None:
    objective, unit = config.objective, config.objective.unit
    started = driver.now()
    samples = driver.measure(objective.samples)
    took = driver.now() - started
    finite = [s for s in samples if isinstance(s, (int, float)) and math.isfinite(s)]
    if len(samples) != objective.samples or len(finite) != len(samples):
        report.fail(f"measure({objective.samples}) returned {len(finite)} finite of {len(samples)}")
        return
    value = aggregate(samples, objective)
    error = standard_error(samples)
    report.ok(
        f"measure({objective.samples}): {objective.aggregate} {value:.4g} {unit}, "
        f"standard error {error:.2g} {unit}, took {took:.2f} s"
    )
    expected = objective.samples * objective.sample_interval_s
    if abs(took - expected) > TIMING_MISMATCH * expected:
        report.warn(
            f"measuring took {took:.2f} s but samples x sample_interval_s = {expected:.2f} s; "
            "the cost model uses the latter"
        )
    floor = config.safety.objective_floor
    if floor is not None and value < floor:
        report.fail(f"objective {value:.4g} is below safety.objective_floor {floor:g}")
