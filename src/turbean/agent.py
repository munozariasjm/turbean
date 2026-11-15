from __future__ import annotations

import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path

SKILL = "turbean-setup"
BUNDLE = "_bundle"
SKILL_DIRS = (".agents/skills", ".claude/skills")
PROMPTS = {
    "claude": f"/{SKILL}",
    "codex": f"${SKILL} Set up turbean for my apparatus.",
}
IGNORED = shutil.ignore_patterns("runs", "__pycache__", "*.pyc", ".DS_Store")


def source_root() -> Path:
    package = Path(__file__).resolve().parent
    bundled = package / BUNDLE
    return bundled if bundled.is_dir() else package.parents[1]


def install(target: Path, root: Path | None = None) -> list[Path]:
    root = root or source_root()
    skill = root / "agents" / SKILL
    if not (skill / "SKILL.md").is_file():
        raise FileNotFoundError(f"no {SKILL} skill under {root}; reinstall turbean")
    installed = []
    for skills_dir in SKILL_DIRS:
        destination = target / skills_dir / SKILL
        if destination.is_symlink():
            destination.unlink()
        elif destination.exists():
            shutil.rmtree(destination)
        shutil.copytree(skill, destination, ignore=IGNORED)
        references = destination / "references"
        references.mkdir(exist_ok=True)
        shutil.copy2(root / "docs" / "config.md", references / "config.md")
        shutil.copytree(root / "examples", references / "examples", ignore=IGNORED)
        installed.append(destination)
    return installed


def find_agent(preferred: str | None = None) -> tuple[str, str] | None:
    for name in [preferred] if preferred else PROMPTS:
        executable = shutil.which(name)
        if executable:
            return name, executable
    return None


def command(agent: str, executable: str) -> list[str]:
    return [executable, PROMPTS[agent]]


def launch(argv: Sequence[str], cwd: Path) -> int:
    process = subprocess.Popen(list(argv), cwd=cwd)
    while True:
        try:
            return process.wait()
        except KeyboardInterrupt:
            continue
