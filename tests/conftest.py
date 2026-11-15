from __future__ import annotations

import copy
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from turbean.config import Config, parse
from turbean.simulation import SimulatedDriver

BASE: dict[str, Any] = {
    "run": {"evaluations": 12, "initial_points": 4},
    "driver": {"target": "turbean.simulation:SimulatedDriver"},
    "objective": {"samples": 5, "sample_interval_s": 0.1},
    "settle": {"tolerance": 0.5, "poll_s": 0.1},
    "safety": {"setpoint_tolerance": 0.5, "retry_backoff_s": 0.0},
    "parameters": [
        {"id": "a", "lower": 0.0, "upper": 100.0, "rate_per_s": 50.0},
        {"id": "b", "lower": -50.0, "upper": 50.0, "rate_per_s": 50.0},
    ],
}


class Bench(SimulatedDriver):
    def __init__(self, **options: Any):
        super().__init__(**options)
        self.writes: list[dict[str, float]] = []
        self.measures = 0
        self.events: dict[int, Callable[[Bench], None]] = {}

    def write_setpoints(self, setpoints: Mapping[str, float]) -> None:
        self.writes.append(dict(setpoints))
        super().write_setpoints(setpoints)

    def measure(self, n: int) -> list[float]:
        self.measures += 1
        if self.measures in self.events:
            self.events[self.measures](self)
        return super().measure(n)

    def force(self, i: str, value: float) -> None:
        self.ramps[i] = (value, value, self.clock)


def raw_config(**sections: dict[str, Any]) -> dict[str, Any]:
    raw = copy.deepcopy(BASE)
    for name, table in sections.items():
        if name == "parameters":
            raw[name] = table
        else:
            raw.setdefault(name, {}).update(table)
    return raw


@pytest.fixture
def make_config(tmp_path: Path) -> Callable[..., Config]:
    def make(**sections: dict[str, Any]) -> Config:
        return parse(raw_config(**sections), tmp_path)

    return make


@pytest.fixture
def make_bench() -> Callable[..., Bench]:
    def make(**options: Any) -> Bench:
        defaults = {
            "start": {"a": 30.0, "b": 20.0},
            "optimum": {"a": 45.0, "b": 5.0},
            "width": {"a": 15.0, "b": 15.0},
            "noise": 0.01,
        }
        return Bench(**{**defaults, **options})

    return make
