from __future__ import annotations

import math

import pytest
import torch

from turbean.config import OptimizerSettings, Parameter
from turbean.optimizer import Optimizer, TrustRegion, cost_aware_argmax

PARAMETERS = (
    Parameter("a", "a", 0.0, 100.0, 50.0),
    Parameter("b", "b", -50.0, 50.0, 50.0),
)
CENTER = {"a": 30.0, "b": 20.0}


def optimizer(seed=0, **settings):
    return Optimizer(PARAMETERS, CENTER, OptimizerSettings(**settings), measure_s=1.0, seed=seed)


def surface(point):
    return math.exp(-(((point["a"] - 45) / 15) ** 2) - ((point["b"] - 5) / 15) ** 2)


def test_trust_region_grows_shrinks_and_restarts():
    region = TrustRegion(OptimizerSettings(success_tolerance=2, failure_tolerance=1), dim=2)
    region.update(1.0)
    region.update(2.0)
    assert region.length == 0.5
    while region.restarts == 0:
        region.update(0.0)
    assert region.length == OptimizerSettings().length_init


def test_trust_region_ignores_negligible_improvement():
    region = TrustRegion(OptimizerSettings(), dim=2)
    region.update(1.0)
    region.update(1.0005)
    assert region.failures == 1


def test_cost_aware_argmax_prefers_cheap_improvement():
    sample = torch.tensor([3.0, 2.5, 0.0])
    cost = torch.tensor([100.0, 1.0, 1.0])
    assert cost_aware_argmax(sample, cost, best=1.0, alpha=1.0) == 1
    assert cost_aware_argmax(sample, cost, best=1.0, alpha=0.0) == 0
    assert cost_aware_argmax(sample, cost, best=5.0, alpha=1.0) == 0


def test_initial_design_starts_at_center_inside_trust_region():
    design = optimizer().initial_design(6)
    assert design[0] == pytest.approx(CENTER)
    for point in design:
        assert abs(point["a"] - CENTER["a"]) <= 0.125 * 100 + 1e-9
        assert abs(point["b"] - CENTER["b"]) <= 0.125 * 100 + 1e-9
    assert optimizer().initial_design(1) == [pytest.approx(CENTER)]


def test_best_tracks_highest_observation():
    tuner = optimizer()
    assert tuner.observe(CENTER, 1.0)
    assert not tuner.observe({"a": 10.0, "b": 0.0}, 0.5)
    assert tuner.observe({"a": 40.0, "b": 5.0}, 2.0)
    assert tuner.best_setpoints == pytest.approx({"a": 40.0, "b": 5.0})


def suggestions(scale):
    tuner = optimizer(seed=3)
    for point in tuner.initial_design(5):
        tuner.observe(point, scale * surface(point))
    return tuner.suggest()


def test_suggestions_do_not_depend_on_objective_units():
    assert suggestions(1e-12) == pytest.approx(suggestions(1.0), abs=1e-6)


def test_suggestions_stay_in_bounds_and_move_toward_optimum():
    tuner = optimizer(seed=1)
    for point in tuner.initial_design(4):
        tuner.observe(point, surface(point))
    start = tuner.best_value
    for _ in range(10):
        point = tuner.suggest()
        assert 0.0 <= point["a"] <= 100.0 and -50.0 <= point["b"] <= 50.0
        tuner.observe(point, surface(point))
    assert tuner.best_value > start
