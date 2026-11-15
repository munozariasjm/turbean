from __future__ import annotations

import json
import math
import time
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import quote
from urllib.request import Request, urlopen

from turbean import Driver, Fault, Intervention

CURRENT_UNITS = {"A": 1.0, "mA": 1e-3, "uA": 1e-6, "µA": 1e-6, "nA": 1e-9, "pA": 1e-12}
FAULT_STATES = ("trip", "error", "stale")


def flatten(systems: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        f"{sid}/{channel['id']}": channel
        for sid, system in systems.items()
        for channel in system.get("channels", [])
    }


class SuguiDriver(Driver):
    def __init__(
        self,
        url: str = "http://127.0.0.1:8600",
        measurement_system: str = "fc5_pico",
        expected_cup: str = "",
        magnitude_readback: Sequence[str] = ("iseg", "caen"),
        follower_tolerance: float = 0.05,
        stale_after_s: float = 10.0,
        timeout_s: float = 90.0,
    ):
        self.url = url.rstrip("/")
        self.measurement_system = measurement_system
        self.expected_cup = expected_cup
        self.magnitude_readback = tuple(magnitude_readback)
        self.follower_tolerance = follower_tolerance
        self.stale_after_s = stale_after_s
        self.timeout_s = timeout_s
        self.modes: dict[str, str] = {}
        self.write_generations: dict[str, int] = {}
        self.followers: dict[str, dict[str, float]] = {}

    def request(self, path: str, body: Mapping[str, Any] | None = None) -> Any:
        data = None if body is None else json.dumps(body, allow_nan=False).encode()
        request = Request(self.url + path, data=data, headers={"Content-Type": "application/json"})
        with urlopen(request, timeout=self.timeout_s) as response:
            return json.load(response)

    def systems(self) -> dict[str, Any]:
        return self.request("/api/state")["systems"]

    def channels(self) -> dict[str, dict[str, Any]]:
        return flatten(self.systems())

    def connect(self) -> None:
        self.modes = {sid: system.get("mode") for sid, system in self.systems().items()}

    def check(self, ids: Sequence[str]) -> None:
        systems = self.systems()
        followed = [key for followers in self.followers.values() for key in followers]
        for sid in {key.split("/", 1)[0] for key in [*ids, *followed]} | {self.measurement_system}:
            system = systems.get(sid, {})
            if not system.get("connected") or system.get("error"):
                raise Fault(f"{sid}: disconnected or in error: {system.get('error')}")
            if time.time() - system.get("ts", 0) > self.stale_after_s:
                raise Fault(f"{sid}: state is stale")
            if system.get("mode") != self.modes.get(sid):
                raise Intervention(f"{sid}: mode changed to {system.get('mode')}")
        cup = systems[self.measurement_system].get("selected_fc")
        if self.expected_cup and cup != self.expected_cup:
            raise Intervention(f"measurement cup is {cup}, expected {self.expected_cup}")
        channels = flatten(systems)
        for key in [*ids, *followed]:
            channel = channels[key]
            extra = channel.get("extra", {})
            if not channel.get("output") or channel.get("status") in FAULT_STATES:
                raise Intervention(f"{key}: output off or in {channel.get('status')}")
            if extra.get("ramp") or extra.get("schedule"):
                raise Intervention(f"{key}: a ramp or schedule is active")
        for followers in self.followers.values():
            for key, value in followers.items():
                if not abs(channels[key]["vset"] - value) <= self.follower_tolerance:
                    raise Intervention(f"{key}: follower setpoint changed outside tuning")

    def read_setpoints(self, ids: Sequence[str]) -> dict[str, float]:
        channels = self.channels()
        return {key: float(channels[key]["vset"]) for key in ids}

    def write_setpoints(self, setpoints: Mapping[str, float]) -> None:
        for key, value in setpoints.items():
            sid, cid = key.split("/", 1)
            path = f"/api/{quote(sid, safe='')}/channel/{quote(cid, safe='')}/set"
            reply = self.request(path, {"param": "vset", "value": value})
            self.write_generations[key] = reply["channel"]["last_write_generation"]
            followers = {}
            for coupled in reply.get("coupled", []):
                if "error" in coupled:
                    raise Fault(f"{key}: follower write failed: {coupled['error']}")
                follower = f"{coupled['system']}/{coupled['channel']}"
                followers[follower] = coupled["vset"]
                self.write_generations[follower] = coupled["last_write_generation"]
            self.followers[key] = followers

    def fresh(self, channels: dict[str, dict[str, Any]], key: str) -> float:
        channel = channels[key]
        cutoff = max(self.write_generations.get(key, 0), channel.get("last_write_generation", 0))
        sampled_at = channel.get("readback_ts")
        if (
            channel.get("readback_generation", 0) <= cutoff
            or not isinstance(sampled_at, (int, float))
            or time.time() - sampled_at > self.stale_after_s
        ):
            return math.nan
        value = channel.get("vmeas")
        if not isinstance(value, (int, float)) or not math.isfinite(value):
            raise Fault(f"{key}: invalid readback {value!r}")
        return abs(value) if key.split("/", 1)[0] in self.magnitude_readback else value

    def read_readback(self, ids: Sequence[str]) -> dict[str, float]:
        channels = self.channels()
        readback = {}
        for key in ids:
            followers = self.followers.get(key, {})
            pending = any(math.isnan(self.fresh(channels, f)) for f in followers)
            readback[key] = math.nan if pending else self.fresh(channels, key)
        return readback

    def measure(self, n: int) -> list[float]:
        reply = self.request(f"/api/{self.measurement_system}/measure", {"samples": n})
        scale = CURRENT_UNITS.get(reply.get("unit"))
        if scale is None:
            raise Fault(f"measurement has unknown unit {reply.get('unit')!r}")
        return [sample * scale for sample in reply.get("samples", [])]
