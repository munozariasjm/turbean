from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

import torch
from botorch.fit import fit_gpytorch_mll
from botorch.models import SingleTaskGP
from gpytorch.mlls import ExactMarginalLogLikelihood
from torch.quasirandom import SobolEngine

from turbean.config import OptimizerSettings, Parameter

DTYPE = torch.double
IMPROVEMENT_MARGIN = 1e-3
PERTURBED_DIMENSIONS = 20.0


class TrustRegion:
    def __init__(self, settings: OptimizerSettings, dim: int):
        self.settings = settings
        self.failure_tolerance = settings.failure_tolerance or max(4, dim)
        self.length = settings.length_init
        self.successes = 0
        self.failures = 0
        self.restarts = 0
        self.best = -math.inf

    def update(self, value: float) -> None:
        margin = IMPROVEMENT_MARGIN * abs(self.best) if math.isfinite(self.best) else 0.0
        if value > self.best + margin:
            self.successes += 1
            self.failures = 0
        else:
            self.failures += 1
            self.successes = 0
        if self.successes >= self.settings.success_tolerance:
            self.length = min(2.0 * self.length, self.settings.length_max)
            self.successes = 0
        if self.failures >= self.failure_tolerance:
            self.length /= 2.0
            self.failures = 0
        if self.length < self.settings.length_min:
            self.length = self.settings.length_init
            self.restarts += 1
        self.best = max(self.best, value)

    def snapshot(self) -> dict[str, Any]:
        return {
            "length": self.length,
            "successes": self.successes,
            "failures": self.failures,
            "restarts": self.restarts,
        }


def cost_aware_argmax(sample: torch.Tensor, cost_s: torch.Tensor, best: float, alpha: float) -> int:
    improvement = sample - best
    improving = improvement > 0
    if alpha == 0 or not improving.any():
        return int(sample.argmax())
    score = improvement / cost_s.clamp(min=1e-9).pow(alpha)
    score[~improving] = -torch.inf
    return int(score.argmax())


class Optimizer:
    def __init__(
        self,
        parameters: Sequence[Parameter],
        center: Mapping[str, float],
        settings: OptimizerSettings,
        measure_s: float,
        seed: int,
    ):
        self.ids = tuple(p.id for p in parameters)
        self.dim = len(self.ids)
        self.lower = torch.tensor([p.lower for p in parameters], dtype=DTYPE)
        self.span = torch.tensor([p.upper - p.lower for p in parameters], dtype=DTYPE)
        self.rate = torch.tensor([p.rate_per_s for p in parameters], dtype=DTYPE)
        self.cost_alpha = settings.cost_alpha
        self.measure_s = measure_s
        self.trust_region = TrustRegion(settings, self.dim)
        self.n_candidates = min(5000, max(2000, 200 * self.dim))
        torch.manual_seed(seed)
        self.sobol = SobolEngine(self.dim, scramble=True, seed=seed)
        self.x = torch.empty(0, self.dim, dtype=DTYPE)
        self.y = torch.empty(0, dtype=DTYPE)
        self.center = self.to_unit(center)
        self.position = self.center.clone()
        self.best_value: float | None = None

    @property
    def n_observations(self) -> int:
        return len(self.y)

    @property
    def best_setpoints(self) -> dict[str, float]:
        return self.to_setpoints(self.center)

    def initial_design(self, n: int) -> list[dict[str, float]]:
        design = [self.to_setpoints(self.center)]
        if n > 1:
            lo, hi = self.box(torch.ones(self.dim, dtype=DTYPE))
            points = lo + self.sobol.draw(n - 1).to(DTYPE) * (hi - lo)
            design.extend(self.to_setpoints(row) for row in points)
        return design

    def observe(self, setpoints: Mapping[str, float], value: float) -> bool:
        x = self.add(setpoints, value)
        self.trust_region.update(value)
        self.position = x
        return self.promote(x, value)

    def seed(self, setpoints: Mapping[str, float], value: float) -> bool:
        x = self.add(setpoints, value)
        self.trust_region.best = max(self.trust_region.best, value)
        return self.promote(x, value)

    def settle_s(self, setpoints: Mapping[str, float]) -> float:
        return float(self.settle_times(self.to_unit(setpoints).unsqueeze(0))[0])

    def suggest(self) -> dict[str, float]:
        if self.n_observations < 2:
            raise RuntimeError("the optimizer needs at least 2 observations before suggesting")
        scaled = (self.y - self.y.mean()) / self.y.std().clamp(min=torch.finfo(DTYPE).tiny)
        model = SingleTaskGP(self.x, scaled.unsqueeze(-1))
        fit_gpytorch_mll(ExactMarginalLogLikelihood(model.likelihood, model))
        candidates = self.candidates(model)
        with torch.no_grad():
            sample = model.posterior(candidates).rsample(torch.Size([1])).reshape(-1)
        cost_s = self.settle_times(candidates) + self.measure_s
        index = cost_aware_argmax(sample, cost_s, float(scaled.max()), self.cost_alpha)
        return self.to_setpoints(candidates[index])

    def add(self, setpoints: Mapping[str, float], value: float) -> torch.Tensor:
        x = self.to_unit(setpoints)
        self.x = torch.cat([self.x, x.unsqueeze(0)])
        self.y = torch.cat([self.y, torch.tensor([value], dtype=DTYPE)])
        return x

    def promote(self, x: torch.Tensor, value: float) -> bool:
        if self.best_value is not None and value <= self.best_value:
            return False
        self.center = x
        self.best_value = value
        return True

    def box(self, weights: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        half = weights * self.trust_region.length / 2.0
        return (self.center - half).clamp(0.0, 1.0), (self.center + half).clamp(0.0, 1.0)

    def candidates(self, model: SingleTaskGP) -> torch.Tensor:
        kernel = getattr(model.covar_module, "base_kernel", model.covar_module)
        weights = kernel.lengthscale.detach().reshape(-1).to(DTYPE)
        weights = weights / weights.mean()
        weights = weights / weights.prod().pow(1.0 / self.dim)
        lo, hi = self.box(weights)
        n = self.n_candidates
        points = lo + self.sobol.draw(n).to(DTYPE) * (hi - lo)
        mask = torch.rand(n, self.dim) <= min(PERTURBED_DIMENSIONS / self.dim, 1.0)
        untouched = ~mask.any(dim=1)
        mask[untouched, torch.randint(0, self.dim, (int(untouched.sum()),))] = True
        candidates = self.center.expand(n, self.dim).clone()
        candidates[mask] = points[mask]
        return candidates

    def settle_times(self, x: torch.Tensor) -> torch.Tensor:
        return ((x - self.position).abs() * self.span / self.rate).max(dim=-1).values

    def to_unit(self, setpoints: Mapping[str, float]) -> torch.Tensor:
        values = torch.tensor([setpoints[i] for i in self.ids], dtype=DTYPE)
        return (values - self.lower) / self.span

    def to_setpoints(self, x: torch.Tensor) -> dict[str, float]:
        values = self.lower + x * self.span
        return {i: float(v) for i, v in zip(self.ids, values, strict=True)}
