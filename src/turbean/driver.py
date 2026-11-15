from __future__ import annotations

import importlib
import importlib.util
import time
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from turbean.config import ConfigError


class Intervention(Exception):
    pass


class Fault(Exception):
    pass


class Driver(ABC):
    def connect(self) -> None:
        pass

    def disconnect(self) -> None:
        pass

    def check(self, ids: Sequence[str]) -> None:
        pass

    def now(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    @abstractmethod
    def read_setpoints(self, ids: Sequence[str]) -> dict[str, float]: ...

    @abstractmethod
    def write_setpoints(self, setpoints: Mapping[str, float]) -> None: ...

    @abstractmethod
    def read_readback(self, ids: Sequence[str]) -> dict[str, float] | None: ...

    @abstractmethod
    def measure(self, n: int) -> list[float]: ...


def load_driver(target: str, options: Mapping[str, Any], base_dir: Path) -> Driver:
    module_name, _, class_name = target.partition(":")
    if module_name.endswith(".py"):
        path = base_dir / module_name
        if not path.is_file():
            raise ConfigError(f"driver.target: no file {path}")
        spec = importlib.util.spec_from_file_location(path.stem, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    else:
        module = importlib.import_module(module_name)
    cls = getattr(module, class_name, None)
    if not (isinstance(cls, type) and issubclass(cls, Driver)):
        raise ConfigError(f"driver.target: {target} is not a turbean Driver subclass")
    return cls(**options)
