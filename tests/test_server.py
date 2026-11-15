from __future__ import annotations

import json
import shutil
import threading
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from turbean.server import Console, serve

EXAMPLE = Path(__file__).parent.parent / "examples" / "simulation" / "turbean.toml"


@pytest.fixture
def gui(tmp_path):
    config_path = tmp_path / "turbean.toml"
    shutil.copy(EXAMPLE, config_path)
    console = Console(config_path)
    server = serve(console, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}"

    def call(path, body=None):
        data = None if body is None else json.dumps(body).encode()
        request = Request(url + path, data=data, headers={"Content-Type": "application/json"})
        with urlopen(request, timeout=30) as response:
            return json.load(response) if path.startswith("/api/") else response.read().decode()

    yield call
    console.shutdown()
    server.shutdown()
    server.server_close()


def error_of(call, path, body=None):
    with pytest.raises(HTTPError) as caught:
        call(path, body)
    return caught.value.code, json.load(caught.value)["error"]


def small(config, evaluations=5):
    config["run"]["evaluations"] = evaluations
    config["run"]["initial_points"] = 3
    return config


def wait_until_idle(call):
    deadline = time.monotonic() + 60
    while (status := call("/api/status"))["active"]:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    return status


def test_serves_the_page(gui):
    page = gui("/")
    assert "<title>turbean</title>" in page
    assert "loadConfig" in gui("/app.js")


def test_session_export_import_round_trip(gui):
    config = gui("/api/session")["config"]
    toml = gui("/api/export", {"config": config})["toml"]
    assert gui("/api/import", {"toml": toml})["config"] == config


def test_invalid_config_is_rejected_with_reason(gui):
    config = gui("/api/session")["config"]
    config["run"]["evaluations"] = 0
    code, error = error_of(gui, "/api/start", {"config": config})
    assert code == 400
    assert "run.evaluations" in error


def test_reads_the_apparatus(gui):
    config = gui("/api/session")["config"]
    reading = gui("/api/read", {"config": config})
    assert reading["setpoints"]["focus"] == 200.0
    assert reading["readback"]["focus"] == 200.0


def test_run_finishes_and_is_saved(gui):
    config = small(gui("/api/session")["config"])
    started = gui("/api/start", {"config": config, "intent": "gui test"})
    assert started["active"] and started["intent"] == "gui test"
    status = wait_until_idle(gui)
    assert status["state"] == "finished"
    assert len(status["records"]) == 5
    assert status["outcome"]["restored"] == status["outcome"]["best_setpoints"]
    runs = gui("/api/runs")["runs"]
    assert runs == [status["run_id"]]
    saved = gui(f"/api/runs/{runs[0]}")
    assert len(saved["records"]) == 5
    assert saved["run"]["intent"] == "gui test"
    assert saved["outcome"]["reason"] == "finished"


def test_seeding_from_a_saved_run(gui):
    config = small(gui("/api/session")["config"])
    gui("/api/start", {"config": config})
    first = wait_until_idle(gui)["run_id"]
    gui("/api/start", {"config": config, "seed_from": first})
    wait_until_idle(gui)
    second = gui("/api/runs")["runs"][0]
    phases = [r["phase"] for r in gui(f"/api/runs/{second}")["records"]]
    assert phases.count("seed") == 5


def test_stop_ends_the_run(gui):
    config = small(gui("/api/session")["config"], evaluations=200)
    gui("/api/start", {"config": config})
    gui("/api/stop", {})
    status = wait_until_idle(gui)
    assert status["state"] == "stopped"
    assert len(status["records"]) < 200


def test_unknown_runs_and_routes(gui):
    assert error_of(gui, "/api/runs/..%2F..%2Fetc")[0] == 404
    assert error_of(gui, "/api/nothing")[0] == 404
    assert error_of(gui, "/api/start", {})[0] == 400
