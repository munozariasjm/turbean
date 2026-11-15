from __future__ import annotations

import argparse
import sys
import warnings
import webbrowser
from pathlib import Path
from typing import Any

from linear_operator.utils.warnings import NumericalWarning

from turbean import agent
from turbean.check import run_check
from turbean.config import ConfigError, load
from turbean.driver import load_driver
from turbean.server import Console, serve
from turbean.tuner import Tuner


def report(unit: str) -> Any:
    def show(record: dict[str, Any]) -> None:
        mark = "*" if record["improved"] else " "
        print(
            f"{record['index']:4d} {record['phase']:<4} {record['value']:+.4g} {unit} {mark} "
            f"best {record['best_value']:+.4g}  settle {record['settle_s']:.1f} s",
            flush=True,
        )

    return show


def tune(args: argparse.Namespace) -> int:
    config = load(args.config)
    driver = load_driver(config.driver.target, config.driver.options, config.base_dir)
    outcome = Tuner(
        config,
        driver,
        intent=args.intent,
        seed_from=args.seed_from,
        observers=[report(config.objective.unit)],
    ).run()
    print(f"\n{outcome.reason}: {outcome.evaluations} evaluations, run in {outcome.run_dir}")
    if outcome.error:
        print(f"error: {outcome.error}", file=sys.stderr)
    if outcome.best_value is not None:
        print(f"best {outcome.best_value:+.4g} {config.objective.unit}")
        for name, value in outcome.best_setpoints.items():
            print(f"  {name:<20} {value:.6g}")
    if outcome.restored is not None:
        print(
            "restored to the setpoints above"
            if outcome.restored == outcome.best_setpoints
            else "restored to the initial setpoints"
        )
    elif outcome.restore_error:
        print(f"restore failed: {outcome.restore_error}", file=sys.stderr)
    else:
        print("setpoints left as they are")
    return 0 if outcome.reason in ("finished", "stopped") else 1


def operate(args: argparse.Namespace) -> int:
    console = Console(args.config)
    server = serve(console, args.port)
    url = f"http://127.0.0.1:{server.server_address[1]}"
    print(f"turbean GUI for {args.config} at {url} (Ctrl+C to quit)", flush=True)
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        if console.active:
            print("stopping the run and restoring setpoints...", flush=True)
        console.shutdown()
    finally:
        server.server_close()
    return 0


def check(args: argparse.Namespace) -> int:
    config = load(args.config)
    driver = load_driver(config.driver.target, config.driver.options, config.base_dir)
    return 0 if run_check(config, driver) else 1


def setup(args: argparse.Namespace) -> int:
    target = args.directory.resolve()
    target.mkdir(parents=True, exist_ok=True)
    for path in agent.install(target):
        print(f"installed the {agent.SKILL} skill in {path}")
    found = None if args.no_launch else agent.find_agent(args.agent)
    if found is None:
        if not args.no_launch:
            wanted = args.agent or " or ".join(agent.PROMPTS)
            print(f"\n{wanted} was not found on PATH.")
        print(f"\nTo start the guided setup, open a coding agent in {target} and run:")
        for name, prompt in agent.PROMPTS.items():
            print(f"  {name} {prompt.split()[0]!r}")
        return 0 if args.no_launch else 1
    name, executable = found
    print(f"\nstarting {name} in {target}", flush=True)
    return agent.launch(agent.command(name, executable), target)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="turbean")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="tune the apparatus described by a config file")
    run.add_argument("config", type=Path)
    run.add_argument("--intent", default="", help="why this run is being made")
    run.add_argument("--seed-from", type=Path, help="previous run directory to learn from")
    run.set_defaults(command=tune)
    gui = commands.add_parser("gui", help="open the operator GUI for a config file")
    gui.add_argument("config", type=Path)
    gui.add_argument("--port", type=int, default=8650)
    gui.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    gui.set_defaults(command=operate)
    inspect = commands.add_parser("check", help="read-only check of a driver and config")
    inspect.add_argument("config", type=Path)
    inspect.set_defaults(command=check)
    guide = commands.add_parser("setup", help="start a coding agent that sets turbean up with you")
    guide.add_argument("directory", type=Path, nargs="?", default=Path("."))
    guide.add_argument("--agent", choices=sorted(agent.PROMPTS), help="default: first on PATH")
    guide.add_argument("--no-launch", action="store_true", help="only install the skill")
    guide.set_defaults(command=setup)
    args = parser.parse_args(argv)
    warnings.filterwarnings("ignore", category=NumericalWarning)
    try:
        return args.command(args)
    except ConfigError as exc:
        parser.error(str(exc))
