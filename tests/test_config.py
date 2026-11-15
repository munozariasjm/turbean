from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from conftest import raw_config

from turbean.config import ConfigError, dump, load, parse

EXAMPLES = sorted((Path(__file__).parent.parent / "examples").glob("*/turbean.toml"))


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.parent.name)
def test_examples_load(path):
    config = load(path)
    assert config.parameters
    assert config.base_dir == path.parent


def test_defaults_and_coercion(tmp_path):
    raw = raw_config(parameters=[{"id": "x", "lower": 0, "upper": 10, "rate_per_s": 1}])
    config = parse(raw, tmp_path)
    parameter = config.parameters[0]
    assert parameter.name == "x"
    assert parameter.lower == 0.0 and isinstance(parameter.lower, float)
    assert config.run.seed == 0
    assert config.safety.restore == "best"
    assert config.safety.restore_on_fault is False


@pytest.mark.parametrize(
    ("sections", "message"),
    [
        ({"extra": {}}, "unknown sections"),
        ({"run": {"evaluation": 3}}, "unknown keys"),
        ({"run": {"evaluations": "3"}}, "run.evaluations must be int"),
        ({"run": {"evaluations": True}}, "run.evaluations must be int"),
        ({"run": {"evaluations": 0}}, "run.evaluations"),
        ({"settle": {"tolerance": float("inf")}}, "must be finite"),
        ({"objective": {"direction": "up"}}, "objective.direction"),
        ({"objective": {"aggregate": "median"}}, "objective.aggregate"),
        ({"optimizer": {"length_init": 2.0}}, "optimizer lengths"),
        ({"safety": {"restore": "never"}}, "safety.restore"),
        ({"safety": {"collapse_fraction": 1.5}}, "collapse_fraction"),
        ({"driver": {"target": "no_colon"}}, "driver.target"),
        ({"parameters": []}, "at least one"),
    ],
)
def test_invalid_sections(tmp_path, sections, message):
    with pytest.raises(ConfigError, match=message):
        parse(raw_config(**sections), tmp_path)


def test_missing_required_key(tmp_path):
    raw = raw_config()
    del raw["safety"]["setpoint_tolerance"]
    with pytest.raises(ConfigError, match=r"safety.setpoint_tolerance is required"):
        parse(raw, tmp_path)


def parameter(**overrides):
    return {"id": "x", "lower": 0.0, "upper": 10.0, "rate_per_s": 1.0, **overrides}


@pytest.mark.parametrize(
    ("parameters", "message"),
    [
        ([parameter(), parameter()], "duplicate parameter ids"),
        ([parameter(lower=10.0)], "lower must be below upper"),
        ([parameter(start=11.0)], "outside"),
        ([parameter(pinned=True)], "at least one parameter must be unpinned"),
        ([parameter(rate_per_s=0.0)], "rate_per_s must be positive"),
        ([parameter(unit="V")], "unknown keys"),
    ],
)
def test_invalid_parameters(tmp_path, parameters, message):
    with pytest.raises(ConfigError, match=message):
        parse(raw_config(parameters=parameters), tmp_path)


def test_pinned_parameter_may_have_equal_bounds(tmp_path):
    parameters = [parameter(), parameter(id="held", lower=5.0, upper=5.0, pinned=True)]
    config = parse(raw_config(parameters=parameters), tmp_path)
    assert [p.id for p in config.free] == ["x"]


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.parent.name)
def test_dump_round_trips(path):
    config = load(path)
    assert parse(tomllib.loads(dump(config.as_dict())), config.base_dir) == config
