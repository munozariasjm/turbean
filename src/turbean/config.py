from __future__ import annotations

import json
import math
import tomllib
from dataclasses import MISSING, dataclass, field, fields
from pathlib import Path
from types import UnionType
from typing import Any, get_args, get_origin, get_type_hints


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class RunSettings:
    evaluations: int = 30
    initial_points: int = 6
    seed: int = 0
    output_dir: str = "runs"


@dataclass(frozen=True)
class DriverSettings:
    target: str
    options: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ObjectiveSettings:
    samples: int
    sample_interval_s: float
    direction: str = "maximize"
    unit: str = ""
    aggregate: str = "mean"
    ema_alpha: float = 0.25


@dataclass(frozen=True)
class SettleSettings:
    tolerance: float
    timeout_s: float = 30.0
    poll_s: float = 0.5
    dwell_s: float = 0.0


@dataclass(frozen=True)
class OptimizerSettings:
    cost_alpha: float = 0.5
    length_init: float = 0.25
    length_min: float = 0.5**7
    length_max: float = 1.6
    success_tolerance: int = 3
    failure_tolerance: int | None = None


@dataclass(frozen=True)
class SafetySettings:
    setpoint_tolerance: float
    restore: str = "best"
    restore_on_fault: bool = False
    retries: int = 2
    retry_backoff_s: float = 0.5
    preflight: bool = True
    objective_floor: float | None = None
    collapse_fraction: float | None = None
    collapse_samples: int = 20


@dataclass(frozen=True)
class Parameter:
    id: str
    name: str
    lower: float
    upper: float
    rate_per_s: float
    start: float | None = None
    pinned: bool = False


@dataclass(frozen=True)
class Config:
    run: RunSettings
    driver: DriverSettings
    objective: ObjectiveSettings
    settle: SettleSettings
    optimizer: OptimizerSettings
    safety: SafetySettings
    parameters: tuple[Parameter, ...]
    base_dir: Path

    @property
    def free(self) -> tuple[Parameter, ...]:
        return tuple(p for p in self.parameters if not p.pinned)

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(p.id for p in self.parameters)

    @property
    def output_dir(self) -> Path:
        return self.base_dir / self.run.output_dir

    def as_dict(self) -> dict[str, Any]:
        sections = {f.name: getattr(self, f.name) for f in fields(self) if f.name != "base_dir"}
        return {
            name: [present(p) for p in value] if name == "parameters" else present(value)
            for name, value in sections.items()
        }


def present(settings: Any) -> dict[str, Any]:
    return {key: value for key, value in vars(settings).items() if value is not None}


def dump(raw: dict[str, Any]) -> str:
    lines = []
    for name, table in raw.items():
        if name == "parameters":
            continue
        nested = {key: value for key, value in table.items() if isinstance(value, dict)}
        lines.append(f"[{name}]")
        lines.extend(f"{key} = {toml_value(v)}" for key, v in table.items() if key not in nested)
        for key, value in nested.items():
            lines.extend(["", f"[{name}.{key}]"])
            lines.extend(f"{toml_key(k)} = {toml_value(v)}" for k, v in value.items())
        lines.append("")
    for parameter in raw["parameters"]:
        lines.append("[[parameters]]")
        lines.extend(f"{key} = {toml_value(value)}" for key, value in parameter.items())
        lines.append("")
    return "\n".join(lines)


def toml_key(key: str) -> str:
    return key if key.replace("_", "").replace("-", "").isalnum() else json.dumps(key)


def toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(toml_value(item) for item in value) + "]"
    if isinstance(value, dict):
        items = ", ".join(f"{toml_key(k)} = {toml_value(v)}" for k, v in value.items())
        return "{ " + items + " }"
    raise ConfigError(f"cannot write {value!r} to TOML")


SECTIONS = {
    "run": RunSettings,
    "driver": DriverSettings,
    "objective": ObjectiveSettings,
    "settle": SettleSettings,
    "optimizer": OptimizerSettings,
    "safety": SafetySettings,
}


def load(path: str | Path) -> Config:
    path = Path(path)
    with path.open("rb") as file:
        raw = tomllib.load(file)
    return parse(raw, path.resolve().parent)


def parse(raw: dict[str, Any], base_dir: Path) -> Config:
    unknown = set(raw) - set(SECTIONS) - {"parameters"}
    if unknown:
        raise ConfigError(f"unknown sections: {sorted(unknown)}")
    sections = {name: build(cls, raw.get(name, {}), name) for name, cls in SECTIONS.items()}
    tables = raw.get("parameters", [])
    if not isinstance(tables, list) or not tables:
        raise ConfigError("at least one [[parameters]] entry is required")
    parameters = tuple(
        build(Parameter, {"name": table.get("id"), **table}, f"parameters[{index}]")
        for index, table in enumerate(tables)
    )
    config = Config(**sections, parameters=parameters, base_dir=base_dir)
    validate(config)
    return config


def build(cls: type, table: Any, where: str) -> Any:
    if not isinstance(table, dict):
        raise ConfigError(f"{where} must be a table")
    hints = get_type_hints(cls)
    unknown = set(table) - set(hints)
    if unknown:
        raise ConfigError(f"{where}: unknown keys {sorted(unknown)}")
    values = {}
    for item in fields(cls):
        if item.name in table:
            values[item.name] = coerce(table[item.name], hints[item.name], f"{where}.{item.name}")
        elif item.default is MISSING and item.default_factory is MISSING:
            raise ConfigError(f"{where}.{item.name} is required")
    return cls(**values)


def coerce(value: Any, hint: Any, where: str) -> Any:
    if isinstance(hint, UnionType):
        hint = next(arg for arg in get_args(hint) if arg is not type(None))
    kind = get_origin(hint) or hint
    if kind is float and isinstance(value, int) and not isinstance(value, bool):
        value = float(value)
    if isinstance(value, bool) != (kind is bool) or not isinstance(value, kind):
        raise ConfigError(f"{where} must be {kind.__name__}, got {value!r}")
    if kind is float and not math.isfinite(value):
        raise ConfigError(f"{where} must be finite, got {value!r}")
    return value


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ConfigError(message)


def validate(config: Config) -> None:
    run, objective, settle = config.run, config.objective, config.settle
    optimizer, safety = config.optimizer, config.safety
    require(run.evaluations >= 1, "run.evaluations must be at least 1")
    require(run.initial_points >= 1, "run.initial_points must be at least 1")
    require(run.seed >= 0, "run.seed must be non-negative")
    require(":" in config.driver.target, "driver.target must look like 'module:Class'")
    require(objective.samples >= 1, "objective.samples must be at least 1")
    require(objective.sample_interval_s > 0, "objective.sample_interval_s must be positive")
    require(
        objective.direction in ("maximize", "minimize"),
        "objective.direction must be 'maximize' or 'minimize'",
    )
    require(objective.aggregate in ("mean", "ema"), "objective.aggregate must be 'mean' or 'ema'")
    require(0 < objective.ema_alpha <= 1, "objective.ema_alpha must be in (0, 1]")
    require(settle.tolerance > 0, "settle.tolerance must be positive")
    require(settle.timeout_s > 0, "settle.timeout_s must be positive")
    require(settle.poll_s > 0, "settle.poll_s must be positive")
    require(settle.dwell_s >= 0, "settle.dwell_s must be non-negative")
    require(0 <= optimizer.cost_alpha <= 1, "optimizer.cost_alpha must be in [0, 1]")
    require(
        0 < optimizer.length_min <= optimizer.length_init <= optimizer.length_max,
        "optimizer lengths must satisfy 0 < length_min <= length_init <= length_max",
    )
    require(optimizer.success_tolerance >= 1, "optimizer.success_tolerance must be at least 1")
    require(
        optimizer.failure_tolerance is None or optimizer.failure_tolerance >= 1,
        "optimizer.failure_tolerance must be at least 1",
    )
    require(safety.setpoint_tolerance > 0, "safety.setpoint_tolerance must be positive")
    require(
        safety.restore in ("best", "initial", "leave"),
        "safety.restore must be 'best', 'initial' or 'leave'",
    )
    require(safety.retries >= 0, "safety.retries must be non-negative")
    require(safety.retry_backoff_s >= 0, "safety.retry_backoff_s must be non-negative")
    require(
        safety.collapse_fraction is None or 0 < safety.collapse_fraction < 1,
        "safety.collapse_fraction must be in (0, 1)",
    )
    require(safety.collapse_samples >= 1, "safety.collapse_samples must be at least 1")
    validate_parameters(config.parameters)


def validate_parameters(parameters: tuple[Parameter, ...]) -> None:
    ids = [p.id for p in parameters]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    require(not duplicates, f"duplicate parameter ids: {duplicates}")
    require(any(not p.pinned for p in parameters), "at least one parameter must be unpinned")
    for p in parameters:
        where = f"parameter {p.id!r}"
        require(bool(p.id), "parameter ids must be non-empty")
        require(p.rate_per_s > 0, f"{where}: rate_per_s must be positive")
        if p.pinned:
            require(p.lower <= p.upper, f"{where}: lower must not exceed upper")
        else:
            require(p.lower < p.upper, f"{where}: lower must be below upper")
        if p.start is not None:
            require(
                p.lower <= p.start <= p.upper,
                f"{where}: start {p.start} outside [{p.lower}, {p.upper}]",
            )
