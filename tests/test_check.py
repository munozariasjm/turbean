from turbean.check import run_check


def check(config, bench):
    lines = []
    passed = run_check(config, bench, lines.append)
    return passed, "\n".join(lines)


def test_healthy_setup_passes_without_writing(make_config, make_bench):
    bench = make_bench()
    passed, output = check(make_config(), bench)
    assert passed, output
    assert bench.writes == []
    assert "FAIL" not in output
    assert "nothing was written" in output


def test_readback_far_from_setpoint_fails(make_config, make_bench):
    bench = make_bench()
    bench.ramps["a"] = (0.0, 30.0, bench.clock)
    passed, output = check(make_config(), bench)
    assert not passed
    assert "FAIL" in output and "[a] readback" in output


def test_setpoint_outside_bounds_needs_a_start_value(make_config, make_bench):
    parameters = [
        {"id": "a", "lower": 0.0, "upper": 20.0, "rate_per_s": 50.0},
        {"id": "b", "lower": -50.0, "upper": 50.0, "rate_per_s": 50.0},
    ]
    passed, output = check(make_config(parameters=parameters), make_bench())
    assert not passed
    assert "give it a start value" in output
    parameters[0]["start"] = 10.0
    passed, output = check(make_config(parameters=parameters), make_bench())
    assert passed, output


def test_objective_below_floor_fails(make_config, make_bench):
    passed, output = check(make_config(safety={"objective_floor": 10.0}), make_bench())
    assert not passed
    assert "objective_floor" in output


def test_driver_errors_are_reported_and_disconnect_still_runs(make_config, make_bench):
    parameters = [{"id": "missing", "lower": 0.0, "upper": 1.0, "rate_per_s": 1.0}]
    bench = make_bench()
    disconnected = []
    bench.disconnect = lambda: disconnected.append(True)
    passed, output = check(make_config(parameters=parameters), bench)
    assert not passed
    assert "KeyError" in output
    assert disconnected == [True]


def test_slow_measurement_warns_about_the_cost_model(make_config, make_bench):
    bench = make_bench(sample_interval_s=1.0)
    passed, output = check(make_config(), bench)
    assert passed, output
    assert "warn  measuring took" in output
