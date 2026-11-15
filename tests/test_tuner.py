from __future__ import annotations

import json
import math
import threading

import pytest

from turbean.tuner import Tuner


def run(config, driver, **options):
    return Tuner(config, driver, **options).run()


def lines(run_dir):
    return [json.loads(line) for line in (run_dir / "evaluations.jsonl").read_text().splitlines()]


def test_finished_run_improves_records_and_restores_best(make_config, make_bench):
    config = make_config()
    bench = make_bench()
    start_value = bench.truth()
    outcome = run(config, bench, intent="test")
    assert outcome.reason == "finished"
    assert outcome.evaluations == 12
    assert outcome.best_value > 2 * start_value
    assert outcome.restored == outcome.best_setpoints
    assert bench.read_setpoints(["a", "b"]) == pytest.approx(outcome.best_setpoints)
    records = lines(outcome.run_dir)
    assert [r["phase"] for r in records] == ["init"] * 4 + ["bo"] * 8
    assert records[0]["setpoints"] == {"a": 30.0, "b": 20.0}
    metadata = json.loads((outcome.run_dir / "run.json").read_text())
    assert metadata["intent"] == "test"
    best = json.loads((outcome.run_dir / "best.json").read_text())
    assert best["value"] == outcome.best_value
    assert json.loads((outcome.run_dir / "outcome.json").read_text())["reason"] == "finished"


def test_minimize_finds_a_dip(make_config, make_bench):
    config = make_config(objective={"direction": "minimize"})
    bench = make_bench(peak=-1.0)
    start_value = bench.truth()
    outcome = run(config, bench)
    assert outcome.best_value < 2 * start_value


def test_start_values_are_written_and_pinned_parameters_held(make_config, make_bench):
    parameters = [
        {"id": "a", "lower": 0.0, "upper": 100.0, "rate_per_s": 50.0, "start": 40.0},
        {
            "id": "b",
            "lower": -50.0,
            "upper": 50.0,
            "rate_per_s": 50.0,
            "start": 0.0,
            "pinned": True,
        },
    ]
    config = make_config(parameters=parameters, run={"evaluations": 6})
    bench = make_bench()
    outcome = run(config, bench)
    assert bench.writes[0] == {"a": 40.0, "b": 0.0}
    assert all("b" not in write for write in bench.writes[1:])
    assert all(r["setpoints"]["b"] == 0.0 for r in lines(outcome.run_dir))
    assert outcome.best_setpoints["b"] == 0.0


def test_stop_signal_ends_run_and_restores(make_config, make_bench):
    stop = threading.Event()
    outcome = run(
        make_config(),
        make_bench(),
        stop=stop,
        observers=[lambda record: record["index"] == 3 and stop.set()],
    )
    assert outcome.reason == "stopped"
    assert outcome.evaluations == 3
    assert outcome.restored == outcome.best_setpoints


def test_intervention_stops_without_writing(make_config, make_bench):
    bench = make_bench()
    bench.events[5] = lambda driver: driver.force("a", 70.0)
    outcome = run(make_config(), bench)
    writes_before = len(bench.writes)
    assert outcome.reason == "intervention"
    assert "a: setpoint is 70.0" in outcome.error
    assert outcome.restored is None
    assert len(bench.writes) == writes_before
    assert bench.read_setpoints(["a"])["a"] == 70.0


def test_intervention_while_settling_is_not_a_fault(make_config, make_bench):
    bench = make_bench()
    original = bench.read_readback

    def operator_moves_b(ids):
        if bench.measures == 3:
            bench.force("b", -40.0)
            return {**original(ids), "b": math.nan}
        return original(ids)

    bench.read_readback = operator_moves_b
    outcome = run(make_config(), bench)
    assert outcome.reason == "intervention"
    assert "b: setpoint is -40.0" in outcome.error


def fail_measurements(driver):
    def broken(n):
        raise OSError("instrument not responding")

    driver.measure = broken


@pytest.mark.parametrize("restore_on_fault", [False, True])
def test_fault_restores_only_when_asked(make_config, make_bench, restore_on_fault):
    bench = make_bench()
    bench.events[4] = fail_measurements
    config = make_config(safety={"restore_on_fault": restore_on_fault})
    outcome = run(config, bench)
    assert outcome.reason == "fault"
    assert "instrument not responding" in outcome.error
    assert outcome.evaluations == 4
    if restore_on_fault:
        assert outcome.restored == outcome.best_setpoints
        assert bench.read_setpoints(["a", "b"]) == pytest.approx(outcome.best_setpoints)
    else:
        assert outcome.restored is None


def test_transient_read_failure_is_retried(make_config, make_bench):
    bench = make_bench()
    original = bench.read_readback
    failures = iter([True, True])

    def flaky(ids):
        if next(failures, False):
            raise TimeoutError("busy")
        return original(ids)

    bench.read_readback = flaky
    outcome = run(make_config(run={"evaluations": 5}), bench)
    assert outcome.reason == "finished"


def test_unsettled_readback_is_a_fault(make_config, make_bench):
    bench = make_bench()
    original = bench.read_readback
    bench.read_readback = lambda ids: {**original(ids), "b": math.nan}
    outcome = run(make_config(safety={"preflight": False}, settle={"timeout_s": 2.0}), bench)
    assert outcome.reason == "fault"
    assert "['b']" in outcome.error


def test_driver_without_readback_skips_confirmation(make_config, make_bench):
    bench = make_bench()
    bench.read_readback = lambda ids: None
    outcome = run(make_config(run={"evaluations": 5}), bench)
    assert outcome.reason == "finished"


def test_collapse_stops_and_restores(make_config, make_bench):
    bench = make_bench()

    def beam_lost(driver):
        driver.peak = 0.0
        driver.noise = 0.0

    bench.events[4] = beam_lost
    config = make_config(safety={"collapse_fraction": 0.2, "collapse_samples": 5})
    outcome = run(config, bench)
    assert outcome.reason == "collapsed"
    assert outcome.evaluations == 4
    assert outcome.restored == outcome.best_setpoints


def test_preflight_floor_blocks_any_write(make_config, make_bench):
    bench = make_bench(peak=1e-3, noise=0.0)
    outcome = run(make_config(safety={"objective_floor": 0.01}), bench)
    assert outcome.reason == "fault"
    assert "objective_floor" in outcome.error
    assert bench.writes == []


def test_start_outside_bounds_is_rejected_before_writing(make_config, make_bench):
    bench = make_bench(start={"a": 150.0, "b": 0.0})
    outcome = run(make_config(), bench)
    assert outcome.reason == "fault"
    assert "give it a start value" in outcome.error
    assert bench.writes == []


def test_seeding_reuses_a_previous_run(make_config, make_bench):
    config = make_config(run={"evaluations": 6})
    first = run(config, make_bench())
    second = run(config, make_bench(), seed_from=first.run_dir)
    records = lines(second.run_dir)
    assert [r["phase"] for r in records] == ["seed"] * 6 + ["init"] + ["bo"] * 5
    assert records[6]["setpoints"] == pytest.approx(first.best_setpoints)


def test_seeding_rejects_different_bounds(make_config, make_bench):
    first = run(make_config(run={"evaluations": 3}), make_bench())
    parameters = [
        {"id": "a", "lower": 0.0, "upper": 90.0, "rate_per_s": 50.0},
        {"id": "b", "lower": -50.0, "upper": 50.0, "rate_per_s": 50.0},
    ]
    outcome = run(make_config(parameters=parameters), make_bench(), seed_from=first.run_dir)
    assert outcome.reason == "fault"
    assert "bounds differ" in outcome.error
