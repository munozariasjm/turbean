from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any


class Recorder:
    def __init__(self, output_dir: Path):
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        run_dir = output_dir / stamp
        suffix = 1
        while run_dir.exists():
            suffix += 1
            run_dir = output_dir / f"{stamp}_{suffix}"
        run_dir.mkdir(parents=True)
        self.run_dir = run_dir

    @property
    def run_id(self) -> str:
        return self.run_dir.name

    def write(self, name: str, data: Any) -> None:
        path = self.run_dir / name
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(json.dumps(data, indent=2, allow_nan=False), encoding="utf-8")
        temporary.replace(path)

    def append(self, record: dict[str, Any]) -> None:
        with (self.run_dir / "evaluations.jsonl").open("a", encoding="utf-8") as file:
            file.write(json.dumps(record, allow_nan=False) + "\n")


def read_run(run_dir: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    metadata = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    lines = (run_dir / "evaluations.jsonl").read_text(encoding="utf-8").splitlines()
    return metadata, [json.loads(line) for line in lines]
