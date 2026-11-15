import re

import pytest

from turbean import agent
from turbean.cli import main

SKILL_DIR = agent.source_root() / "agents" / agent.SKILL
DESCRIPTION_LIMIT = 1024
NAME_PATTERN = r"[a-z0-9]+(-[a-z0-9]+)*"


def frontmatter(path):
    text = path.read_text(encoding="utf-8")
    block = re.match(r"---\n(.*?)\n---\n", text, re.DOTALL).group(1)
    return dict(line.split(": ", 1) for line in block.splitlines())


def test_skill_follows_the_agent_skills_format():
    fields = frontmatter(SKILL_DIR / "SKILL.md")
    assert fields["name"] == SKILL_DIR.name
    assert re.fullmatch(NAME_PATTERN, fields["name"])
    assert 0 < len(fields["description"]) <= DESCRIPTION_LIMIT


def test_skill_links_resolve_once_installed(tmp_path):
    destination = agent.install(tmp_path)[0]
    for path in destination.rglob("*.md"):
        for link in re.findall(r"\]\(([^)#]+)\)", path.read_text(encoding="utf-8")):
            if "://" not in link:
                assert (path.parent / link).exists(), f"{path.name} links to missing {link}"


def test_install_copies_skill_docs_and_examples_for_both_agents(tmp_path):
    installed = agent.install(tmp_path)
    assert installed == [tmp_path / d / agent.SKILL for d in agent.SKILL_DIRS]
    for destination in installed:
        assert (destination / "SKILL.md").is_file()
        assert (destination / "references" / "config.md").is_file()
        assert (destination / "references" / "examples" / "simulation" / "turbean.toml").is_file()
        assert not list(destination.rglob("runs"))


def test_reinstall_replaces_previous_copy(tmp_path):
    destination = agent.install(tmp_path)[0]
    (destination / "stale.md").write_text("old")
    agent.install(tmp_path)
    assert not (destination / "stale.md").exists()


def test_missing_skill_is_reported(tmp_path):
    with pytest.raises(FileNotFoundError):
        agent.install(tmp_path / "target", root=tmp_path)


def test_agent_detection_and_commands(monkeypatch):
    available = {"codex": "/bin/codex"}
    monkeypatch.setattr(agent.shutil, "which", available.get)
    assert agent.find_agent() == ("codex", "/bin/codex")
    assert agent.find_agent("claude") is None
    assert agent.command("claude", "/bin/claude") == ["/bin/claude", "/turbean-setup"]
    assert agent.command("codex", "/bin/codex")[1].startswith("$turbean-setup")


def test_setup_command_installs_and_launches(tmp_path, monkeypatch):
    launched = []
    monkeypatch.setattr(agent.shutil, "which", {"claude": "/bin/claude"}.get)
    monkeypatch.setattr(agent, "launch", lambda argv, cwd: launched.append((argv, cwd)) or 0)
    assert main(["setup", str(tmp_path / "lab")]) == 0
    assert launched == [(["/bin/claude", "/turbean-setup"], tmp_path / "lab")]
    assert (tmp_path / "lab" / ".claude" / "skills" / agent.SKILL / "SKILL.md").is_file()


def test_setup_without_an_agent_explains_what_to_run(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(agent.shutil, "which", lambda name: None)
    assert main(["setup", str(tmp_path), "--agent", "codex"]) == 1
    assert "codex was not found" in capsys.readouterr().out
    assert main(["setup", str(tmp_path), "--no-launch"]) == 0
