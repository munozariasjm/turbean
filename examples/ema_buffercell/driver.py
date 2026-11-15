from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Mapping, Sequence
from typing import Any

from turbean import Driver, Fault

EXECUTABLE_SUFFIX = ".exe" if sys.platform == "win32" else ""


def switched_on(line: str) -> bool:
    value = line.rsplit("=", 1)[-1]
    return "(1)" in value or value.split()[-1] in ("1", "on")


class BufferCellDriver(Driver):
    def __init__(
        self,
        crate_ip: str,
        picoammeter: str,
        sample_interval_s: float = 0.1,
        snmp_bin_dir: str = "",
        snmp_timeout_s: float = 5.0,
        visa_library: str = "",
        header_chars: int = 4,
    ):
        self.crate_ip = crate_ip
        self.picoammeter = picoammeter
        self.sample_interval_s = sample_interval_s
        self.snmp_bin_dir = snmp_bin_dir
        self.snmp_timeout_s = snmp_timeout_s
        self.visa_library = visa_library
        self.header_chars = header_chars
        self.instrument: Any = None

    def connect(self) -> None:
        import pyvisa

        self.instrument = pyvisa.ResourceManager(self.visa_library).open_resource(self.picoammeter)

    def disconnect(self) -> None:
        self.instrument.close()

    def snmp(self, tool: str, community: str, arguments: Sequence[str]) -> list[str]:
        binary = os.path.join(self.snmp_bin_dir, tool + EXECUTABLE_SUFFIX)
        command = [binary, "-v", "2c", "-m", "+WIENER-CRATE-MIB", "-c", community, self.crate_ip]
        result = subprocess.run(
            [*command, *arguments], capture_output=True, text=True, timeout=self.snmp_timeout_s
        )
        if result.returncode != 0:
            raise Fault(f"{tool} failed ({result.returncode}): {result.stderr.strip()}")
        return result.stdout.splitlines()

    def get(self, quantity: str, ids: Sequence[str]) -> dict[str, float]:
        lines = self.snmp("snmpget", "public", [f"{quantity}.u{i}" for i in ids])
        return {i: abs(float(line.split(" ")[-2])) for i, line in zip(ids, lines, strict=True)}

    def check(self, ids: Sequence[str]) -> None:
        lines = self.snmp("snmpget", "public", [f"outputSwitch.u{i}" for i in ids])
        off = [i for i, line in zip(ids, lines, strict=True) if not switched_on(line)]
        if off:
            raise Fault(f"crate outputs are off: {off}")

    def read_setpoints(self, ids: Sequence[str]) -> dict[str, float]:
        return self.get("outputVoltage", ids)

    def read_readback(self, ids: Sequence[str]) -> dict[str, float]:
        return self.get("outputMeasurementTerminalVoltage", ids)

    def write_setpoints(self, setpoints: Mapping[str, float]) -> None:
        bindings = [(f"outputVoltage.u{i}", "F", str(float(v))) for i, v in setpoints.items()]
        self.snmp("snmpset", "guru", [token for binding in bindings for token in binding])

    def measure(self, n: int) -> list[float]:
        samples = []
        for index in range(n):
            if index:
                self.sleep(self.sample_interval_s)
            samples.append(float(self.instrument.read()[self.header_chars :]))
        return samples
