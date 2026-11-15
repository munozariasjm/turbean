from __future__ import annotations

import math
import random
from collections.abc import Mapping, Sequence

from turbean.driver import Driver


class SimulatedDriver(Driver):
    def __init__(
        self,
        start: Mapping[str, float],
        optimum: Mapping[str, float],
        width: Mapping[str, float],
        peak: float = 1.0,
        noise: float = 0.0,
        rate_per_s: float = 100.0,
        sample_interval_s: float = 0.1,
        seed: int = 0,
    ):
        self.optimum = dict(optimum)
        self.width = dict(width)
        self.peak = peak
        self.noise = noise
        self.rate_per_s = rate_per_s
        self.sample_interval_s = sample_interval_s
        self.random = random.Random(seed)
        self.clock = 0.0
        self.ramps = {i: (float(v), float(v), 0.0) for i, v in start.items()}

    def now(self) -> float:
        return self.clock

    def sleep(self, seconds: float) -> None:
        self.clock += seconds

    def delivered(self, i: str) -> float:
        origin, target, started = self.ramps[i]
        travel = self.rate_per_s * (self.clock - started)
        if abs(target - origin) <= travel:
            return target
        return origin + math.copysign(travel, target - origin)

    def truth(self) -> float:
        distance = sum(
            ((self.delivered(i) - c) / self.width[i]) ** 2 for i, c in self.optimum.items()
        )
        return self.peak * math.exp(-0.5 * distance)

    def read_setpoints(self, ids: Sequence[str]) -> dict[str, float]:
        return {i: self.ramps[i][1] for i in ids}

    def write_setpoints(self, setpoints: Mapping[str, float]) -> None:
        for i, value in setpoints.items():
            self.ramps[i] = (self.delivered(i), value, self.clock)

    def read_readback(self, ids: Sequence[str]) -> dict[str, float]:
        return {i: self.delivered(i) for i in ids}

    def measure(self, n: int) -> list[float]:
        samples = []
        for _ in range(n):
            self.sleep(self.sample_interval_s)
            samples.append(self.truth() + self.random.gauss(0.0, self.noise))
        return samples
