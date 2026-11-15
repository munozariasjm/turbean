from __future__ import annotations

import json
import math
import threading
import tomllib
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from turbean.config import Config, ConfigError, dump, parse
from turbean.driver import load_driver
from turbean.recording import read_run
from turbean.tuner import Outcome, Tuner

ASSETS = files("turbean") / "gui"
PAGES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}


class RequestError(Exception):
    def __init__(self, status: HTTPStatus, message: str):
        super().__init__(message)
        self.status = status


def finite(values: dict[str, float] | None) -> dict[str, float | None] | None:
    if values is None:
        return None
    return {key: value if math.isfinite(value) else None for key, value in values.items()}


class Console:
    def __init__(self, config_path: Path):
        self.config_path = config_path.resolve()
        self.base_dir = self.config_path.parent
        with self.config_path.open("rb") as file:
            self.file_config = parse(tomllib.load(file), self.base_dir)
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.thread: threading.Thread | None = None
        self.tuner: Tuner | None = None
        self.config: Config | None = None
        self.intent = ""
        self.records: list[dict[str, Any]] = []
        self.outcome: Outcome | None = None
        self.failure: str | None = None

    @property
    def active(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    @property
    def output_dir(self) -> Path:
        return (self.config or self.file_config).output_dir

    def parse(self, raw: Any) -> Config:
        if not isinstance(raw, dict):
            raise RequestError(HTTPStatus.BAD_REQUEST, "config must be an object")
        try:
            return parse(raw, self.base_dir)
        except ConfigError as exc:
            raise RequestError(HTTPStatus.BAD_REQUEST, str(exc)) from exc

    def session(self) -> dict[str, Any]:
        return {"config_path": str(self.config_path), "config": self.file_config.as_dict()}

    def runs(self) -> list[str]:
        if not self.output_dir.is_dir():
            return []
        found = (d.name for d in self.output_dir.iterdir() if (d / "run.json").is_file())
        return sorted(found, reverse=True)

    def saved(self, run_id: str) -> dict[str, Any]:
        if run_id not in self.runs():
            raise RequestError(HTTPStatus.NOT_FOUND, f"no saved run {run_id!r}")
        run_dir = self.output_dir / run_id
        metadata, records = read_run(run_dir)
        outcome_path = run_dir / "outcome.json"
        outcome = json.loads(outcome_path.read_text()) if outcome_path.is_file() else None
        return {"run_id": run_id, "run": metadata, "records": records, "outcome": outcome}

    def read(self, raw: Any) -> dict[str, Any]:
        if self.active:
            raise RequestError(HTTPStatus.CONFLICT, "the apparatus is busy with a run")
        config = self.parse(raw)
        driver = load_driver(config.driver.target, config.driver.options, config.base_dir)
        driver.connect()
        try:
            setpoints = driver.read_setpoints(config.ids)
            readback = driver.read_readback(config.ids)
        finally:
            driver.disconnect()
        return {"setpoints": finite(setpoints), "readback": finite(readback)}

    def start(self, raw: Any, intent: str, seed_from: str | None) -> dict[str, Any]:
        with self.lock:
            if self.active:
                raise RequestError(HTTPStatus.CONFLICT, "a run is already active")
            config = self.parse(raw)
            if seed_from and seed_from not in self.runs():
                raise RequestError(HTTPStatus.BAD_REQUEST, f"no saved run {seed_from!r}")
            driver = load_driver(config.driver.target, config.driver.options, config.base_dir)
            self.config, self.intent = config, intent
            self.records, self.outcome, self.failure = [], None, None
            self.stop = threading.Event()
            self.tuner = Tuner(
                config,
                driver,
                intent=intent,
                seed_from=config.output_dir / seed_from if seed_from else None,
                stop=self.stop,
                observers=[self.records.append],
            )
            self.thread = threading.Thread(target=self.execute, daemon=True)
            self.thread.start()
        return self.status()

    def shutdown(self) -> None:
        self.stop.set()
        if self.thread is not None:
            self.thread.join()

    def execute(self) -> None:
        try:
            self.outcome = self.tuner.run()
        except Exception as exc:
            self.failure = f"{type(exc).__name__}: {exc}"

    def status(self) -> dict[str, Any]:
        tuner, outcome, active = self.tuner, self.outcome, self.active
        if tuner is None:
            state = "idle"
        elif active:
            state = "stopping" if self.stop.is_set() else "running"
        else:
            state = "error" if self.failure else outcome.reason
        return {
            "active": active,
            "state": state,
            "run_id": tuner.recorder.run_id if tuner else None,
            "intent": self.intent,
            "config": self.config.as_dict() if self.config else None,
            "initial": tuner.initial if tuner else {},
            "records": list(self.records),
            "outcome": outcome.as_dict() if outcome else None,
            "error": self.failure or (outcome.error if outcome else None),
        }

    def handle(self, method: str, path: str, body: dict[str, Any]) -> Any:
        match method, path:
            case "GET", "/api/session":
                return self.session()
            case "GET", "/api/status":
                return self.status()
            case "GET", "/api/runs":
                return {"runs": self.runs()}
            case "GET", _ if path.startswith("/api/runs/"):
                return self.saved(unquote(path.removeprefix("/api/runs/")))
            case "POST", "/api/read":
                return self.read(body["config"])
            case "POST", "/api/start":
                return self.start(body["config"], body.get("intent", ""), body.get("seed_from"))
            case "POST", "/api/stop":
                self.stop.set()
                return self.status()
            case "POST", "/api/export":
                return {"toml": dump(self.parse(body["config"]).as_dict())}
            case "POST", "/api/import":
                return {"config": self.parse(tomllib.loads(body["toml"])).as_dict()}
        raise RequestError(HTTPStatus.NOT_FOUND, f"no route {method} {path}")


def handler_for(console: Console) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            pass

        def send(self, status: HTTPStatus, content: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(content)

        def reply(self, status: HTTPStatus, payload: Any) -> None:
            content = json.dumps(payload, allow_nan=False).encode()
            self.send(status, content, "application/json")

        def do_GET(self) -> None:
            if self.path in PAGES:
                name, content_type = PAGES[self.path]
                self.send(HTTPStatus.OK, (ASSETS / name).read_bytes(), content_type)
            else:
                self.api("GET", {})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", 0))
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError as exc:
                self.reply(HTTPStatus.BAD_REQUEST, {"error": f"invalid JSON: {exc}"})
                return
            self.api("POST", body)

        def api(self, method: str, body: dict[str, Any]) -> None:
            try:
                self.reply(HTTPStatus.OK, console.handle(method, self.path, body))
            except RequestError as exc:
                self.reply(exc.status, {"error": str(exc)})
            except (KeyError, TypeError, ConfigError, tomllib.TOMLDecodeError) as exc:
                self.reply(HTTPStatus.BAD_REQUEST, {"error": f"bad request: {exc}"})
            except Exception as exc:
                self.reply(
                    HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"{type(exc).__name__}: {exc}"}
                )

    return Handler


def serve(console: Console, port: int) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(("127.0.0.1", port), handler_for(console))
