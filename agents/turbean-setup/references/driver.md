# Writing the driver

The driver is a subclass of `turbean.Driver` in `driver.py`, next to
`turbean.toml`. The config names it with `target = "driver.py:ClassName"`
and passes the `[driver.options]` table to its constructor as keyword
arguments. Parameter ids are the strings from `[[parameters]] id`; values
are floats in the units of the config bounds.

## Contract

| Method | When turbean calls it | Must |
|---|---|---|
| `__init__(**options)` | When loading the config; also by `turbean gui` and `turbean check`. | Store options. Do not connect. |
| `connect()` | Once before anything else. | Open connections. Import optional libraries (pyvisa, vendor SDKs) here, so loading the config never needs them. |
| `disconnect()` | Once at the end of every run, whatever the outcome. | Close what `connect` opened. |
| `read_setpoints(ids)` | At the start and before every write, every settle poll and every measurement check. | Return the *commanded* value of every id, as a dict. Keep it cheap. |
| `write_setpoints(setpoints)` | With only the values that changed. | Command them and return immediately. Do not wait for the ramp; turbean waits. Raise if a write fails. |
| `read_readback(ids)` | While waiting for setpoints to arrive, and in the preflight. | Return the *delivered* value of every id in the same units and sign as the setpoints, or `None` if the apparatus has none. Return `nan` for a value not refreshed since the last write. |
| `measure(n)` | Once per evaluation. | Return exactly `n` finite floats in one consistent unit. Pace the samples yourself with `self.sleep(...)`. |
| `check(ids)` | Before every write, during settling, after every measurement. | Return nothing if all is well; raise `Intervention` or `Fault` otherwise. |
| `now()`, `sleep(s)` | Everywhere. | Leave the defaults for real hardware. Only simulations override them. |

turbean itself compares every commanded value with what it last wrote and
raises `Intervention` when one moved by more than
`safety.setpoint_tolerance`. Do not repeat that check in the driver.

Reads and `check` are retried `safety.retries` times before an error ends
the run; writes are never retried. Any exception other than `Intervention`
ends the run as a fault.

## Intervention or Fault

| Raise | Means | Examples | turbean then |
|---|---|---|---|
| `Intervention` | Someone else took control. | An operator switched an output off, changed the operating mode, selected a different detector, started their own ramp, put a supply in local mode. | Stops and never touches the apparatus again. |
| `Fault` | The apparatus or its connection is unhealthy. | Trip or interlock, error state, lost connection, stale or invalid data, a failed write. | Stops; restores setpoints only if `safety.restore_on_fault`. |

When unsure, ask the user: "If this happens, should turbean write to the
apparatus again to restore it?" If no, raise `Intervention`.

## Skeleton

```python
from __future__ import annotations

from collections.abc import Mapping, Sequence

from turbean import Driver, Fault, Intervention


class LabDriver(Driver):
    def __init__(self, address: str, sample_interval_s: float = 0.1):
        self.address = address
        self.sample_interval_s = sample_interval_s
        self.link = None

    def connect(self) -> None:
        import vendor_library

        self.link = vendor_library.open(self.address)

    def disconnect(self) -> None:
        self.link.close()

    def check(self, ids: Sequence[str]) -> None:
        status = self.link.status()
        if status.interlock:
            raise Fault("interlock tripped")
        if status.local_mode:
            raise Intervention("supply switched to local mode")

    def read_setpoints(self, ids: Sequence[str]) -> dict[str, float]:
        return {i: float(self.link.get_setpoint(i)) for i in ids}

    def write_setpoints(self, setpoints: Mapping[str, float]) -> None:
        for i, value in setpoints.items():
            self.link.set_setpoint(i, value)

    def read_readback(self, ids: Sequence[str]) -> dict[str, float] | None:
        return {i: float(self.link.get_measured(i)) for i in ids}

    def measure(self, n: int) -> list[float]:
        samples = []
        for index in range(n):
            if index:
                self.sleep(self.sample_interval_s)
            samples.append(float(self.link.read_signal()))
        return samples
```

## Patterns in the examples

The examples are under [examples/](examples/). Start from the closest one.

| Example | Shows |
|---|---|
| `simulation` | The reference behavior with no hardware: `turbean.simulation:SimulatedDriver`. Useful to try turbean before the driver exists. |
| `ema_buffercell` | A crate driven through command-line tools (`subprocess`, SNMP) and a picoammeter over GPIB with pyvisa imported in `connect`. Non-zero exit codes become `Fault`; readback magnitudes with `abs`. |
| `crema_sugui` | A JSON HTTP control server. `Intervention` when a mode, detector or output changes or a ramp is running; `nan` readback until a reading newer than the last write (generation counters); coupled channels that move with a written one; unit conversion of the measurement to amperes. |

## Common mistakes

- Waiting for the ramp inside `write_setpoints`. turbean predicts the ramp
  from `rate_per_s` and polls the readback itself.
- Returning a cached readback right after a write, so turbean believes the
  setpoint arrived before it did. Return `nan` until the value is fresh.
- Mixing signs or units between setpoints and readback (for example a
  negative supply reporting magnitudes). Convert in the driver.
- Swallowing exceptions. Let errors propagate or raise `Fault` with a
  message the operator understands.
- Connecting in `__init__`. The GUI and `turbean check` construct drivers
  without running a tuning session.
