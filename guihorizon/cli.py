"""Command line for local prediction and supervised ADB execution."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import TypedDict

from PIL import Image

from guihorizon_llm.options import add_model_options, load_predictor, validate_model_options
from guihorizon_server.host import configure as configure_service
from guihorizon_server.host import start as start_service

from .actions import Action
from .agent import GUIHorizon
from .android import AndroidDevice
from .experience import SkillMemory
from .memory import TaskState, TaskUpdate
from .replay import compare_traces, inspect_trace
from .sandbox import PROMPT, SCENARIOS, run_demo
from .skills import Observation
from .telemetry import RunEvent, RunMetrics


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="guihorizon")
    parser.add_argument("--verbose", action="store_true", help="Log action kinds and decisions")
    commands = parser.add_subparsers(dest="command", required=True)
    configure_service(
        commands.add_parser("serve", help="Accept tasks from a paired Android client")
    )
    demo = commands.add_parser(
        "demo", help="Run the offline Settings example without a model or device"
    )
    demo.add_argument("--scenario", choices=SCENARIOS, default="normal")
    demo.add_argument("--trace", type=Path, help="Create a new six-field control trace")
    demo.add_argument(
        "--report", type=Path, help="Create an offline HTML report with synthetic frames"
    )
    demo.add_argument("--max-steps", type=int, default=8, help="Planning rounds, including replans")
    inspect = commands.add_parser("inspect", help="Diagnose or compare control traces offline")
    inspect.add_argument("trace", type=Path)
    inspect.add_argument("--compare", type=Path, metavar="OTHER")
    devices = commands.add_parser("devices", help="List authorized ADB devices")
    devices.add_argument("--adb", default="adb")
    common = argparse.ArgumentParser(add_help=False)
    add_model_options(common)
    predict = commands.add_parser("predict", parents=[common], help="Predict one action")
    predict.add_argument("--image", required=True, type=Path)
    predict.add_argument("--instruction", required=True)
    run = commands.add_parser(
        "run", parents=[common], help="Preview or interact with an ADB device"
    )
    run.add_argument("--device", help="ADB serial. Required if multiple devices are online")
    run.add_argument("--adb", default="adb")
    job = run.add_mutually_exclusive_group(required=True)
    job.add_argument("--task")
    job.add_argument(
        "--resume", type=Path, help="Trusted local state from the same device and screen"
    )
    run.add_argument("--max-steps", type=int, default=20)
    mode = run.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Preview one step (default)")
    mode.add_argument("--execute", action="store_true", help="Review each action interactively")
    run.add_argument(
        "--metrics", action="store_true", help="Include control counters and planning time"
    )
    run.add_argument("--trace", type=Path, help="New JSONL file for action kinds and outcomes")
    run.add_argument(
        "--save-state", type=Path, help="New private file. Includes task and typed text"
    )
    run.add_argument(
        "--goal-screen",
        type=Path,
        metavar="PATH",
        help="Verify exact size and RGB pixels for the initial task. ADD or REPLACE invalidates this goal",
    )
    run.add_argument(
        "--skill-memory", type=Path, metavar="FILE", help="Load a trusted skill snapshot read-only"
    )
    run.add_argument(
        "--save-skills",
        type=Path,
        metavar="FILE",
        help="Save to a new skill snapshot. Requires --execute and --goal-screen",
    )
    run.add_argument(
        "--skill-scope",
        metavar="NAME",
        help="Application or workflow scope required to load or save skills",
    )
    return parser


def _check_run_outputs(
    trace: Path | None, save_state: Path | None, save_skills: Path | None = None
) -> None:
    """Catch known conflicts early. The writers still create each file exclusively."""
    outputs: dict[tuple[int, int, str], str] = {}
    for flag, path in (
        ("--trace", trace),
        ("--save-state", save_state),
        ("--save-skills", save_skills),
    ):
        if path is None:
            continue
        # Existing inputs and all their hard links are occupied outputs too.
        if path.is_symlink() or path.exists():
            raise ValueError(f"Choose a new file for {flag}.")
        if not path.parent.is_dir() or not os.access(path.parent, os.W_OK | os.X_OK):
            raise ValueError(f"Choose an existing writable directory for {flag}.")
        parent = path.parent.stat()
        key = (parent.st_dev, parent.st_ino, os.path.normcase(path.name))
        if key in outputs:
            raise ValueError(f"Use different paths for {outputs[key]} and {flag}.")
        outputs[key] = flag


def _screen_goal(path: Path, state: TaskState) -> Callable[[Observation], bool]:
    """Bind one exact screenshot to the instruction and version at invocation."""
    version, instruction = state.version, state.instruction
    if not path.is_file():
        raise ValueError("Choose a readable image file for --goal-screen.")
    try:
        with Image.open(path) as image:
            if image.width * image.height > 32_000_000 or getattr(image, "is_animated", False):
                raise ValueError("Expected one static screen within the Android pixel limit.")
            size = image.size
            pixels = image.convert("RGB").tobytes()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("Choose a valid, single-frame image for --goal-screen.") from exc

    def matches(view: Observation) -> bool:
        if view.version != version or view.instruction != instruction:
            return False
        frame = view.screen
        if frame.size != size:
            return False
        rgb = frame if frame.mode == "RGB" else frame.convert("RGB")
        return rgb.tobytes() == pixels

    return matches


class _RunOptions(TypedDict, total=False):
    goal: Callable[[Observation], bool]
    experience: SkillMemory


def _run_options(args: argparse.Namespace, state: TaskState) -> _RunOptions:
    options: _RunOptions = {}
    use_skills = args.skill_memory is not None or args.save_skills is not None
    if use_skills and not (args.skill_scope or "").strip():
        raise ValueError("Provide --skill-scope with --skill-memory or --save-skills.")
    if not use_skills and args.skill_scope is not None:
        raise ValueError("--skill-scope requires --skill-memory or --save-skills.")
    if args.save_skills is not None and (not args.execute or args.goal_screen is None):
        raise ValueError("--save-skills requires --execute and --goal-screen.")
    if args.skill_memory is not None and not args.skill_memory.is_file():
        raise ValueError("Choose an existing skill snapshot for --skill-memory.")
    if args.goal_screen is not None:
        options["goal"] = _screen_goal(args.goal_screen, state)
    if use_skills:
        if args.skill_memory is None:
            options["experience"] = SkillMemory(scope=args.skill_scope)
        else:
            options["experience"] = SkillMemory.load(args.skill_memory, scope=args.skill_scope)
    return options


def _approve(action: Action, view: Observation) -> bool | TaskUpdate:
    print(
        f"Check the device ({view.screen.width}x{view.screen.height}). "
        "Refuse payments, sends, deletions, orders and account changes.",
        file=sys.stderr,
    )
    print(json.dumps(asdict(action), ensure_ascii=True), file=sys.stderr)
    print(
        "EXECUTE approves this action. ADD <detail> keeps the goal. "
        "REPLACE <goal> changes it. Anything else stops: ",
        file=sys.stderr,
        end="",
        flush=True,
    )
    reply = sys.stdin.readline().strip()
    command, _, text = reply.partition(" ")
    if command in {"ADD", "REPLACE"} and text.strip():
        return TaskUpdate(text.strip(), replace_goal=command == "REPLACE")
    return reply == "EXECUTE"


def _demo(args: argparse.Namespace) -> int:
    if args.report is not None:
        if args.report.exists() or args.report.is_symlink():
            raise FileExistsError("Choose a new path for the HTML report.")
        if args.trace is not None and args.trace.resolve() == args.report.resolve():
            raise ValueError("Use different paths for the report and trace.")
    metrics = RunMetrics()
    frames = []
    events = []

    def observe(event: RunEvent) -> None:
        metrics(event)
        if args.report is not None:
            events.append(event)

    demo = run_demo(
        args.scenario,
        trace_path=args.trace,
        max_steps=args.max_steps,
        on_event=observe,
        on_frame=(lambda *frame: frames.append(frame)) if args.report is not None else None,
    )
    if args.report is not None:
        from .visualization import write_demo_report

        write_demo_report(args.report, frames, events)
    response = {
        "task": PROMPT,
        "scenario": args.scenario,
        "predictor": "synthetic pixel rules (model slot, no weights)",
        "reason": demo.result.reason,
        "steps": demo.result.steps,
        "approvals": demo.approvals,
        "final_page": demo.page,
        "dark_theme": demo.dark_theme,
        "metrics": metrics.summary(),
    }
    print(json.dumps(response, indent=2))
    return 0 if demo.result.reason == "verified" else 1


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.verbose:
        logging.basicConfig(level=logging.INFO)
    try:
        if args.command == "serve":
            return start_service(args, _approve)
        if args.command == "demo":
            return _demo(args)
        if args.command == "inspect":
            data = (
                inspect_trace(args.trace)
                if args.compare is None
                else compare_traces(args.trace, args.compare)
            )
            print(json.dumps(data, indent=2))
            return 0
        if args.command == "devices":
            print(json.dumps(AndroidDevice.devices(args.adb)))
            return 0
        validate_model_options(args)
        if args.command == "predict":
            if not args.image.is_file():
                raise FileNotFoundError(f"Screenshot not found: {args.image}")
        else:
            if args.execute and not sys.stdin.isatty():
                raise ValueError("--execute requires an interactive terminal.")
            if args.max_steps < 1:
                raise ValueError("--max-steps must be positive.")
            _check_run_outputs(args.trace, args.save_state, args.save_skills)
            state = TaskState.load(args.resume) if args.resume else TaskState(args.task)
            options = _run_options(args, state)
            target = AndroidDevice(args.device, adb=args.adb)
        agent = GUIHorizon(load_predictor(args))
        if args.command == "predict":
            print(json.dumps(agent.predict(args.image, args.instruction).to_history()))
            return 0
        metrics = RunMetrics() if args.metrics else None
        result = agent.run(
            state,
            device=target,
            max_steps=args.max_steps,
            dry_run=not args.execute,
            confirm=_approve,
            trace_path=args.trace,
            on_event=metrics,
            **options,
        )
        if args.save_state:
            result.state.save(args.save_state)
        if args.save_skills:
            options["experience"].save(args.save_skills)
        response = {"reason": result.reason, "steps": result.steps}
        if metrics is not None:
            response["metrics"] = metrics.summary()
        if result.reason == "preview":
            response["action"] = result.last_action.to_history()
        print(json.dumps(response))
        return 0 if result.reason in {"preview", "model_stop", "verified"} else 1
    except (OSError, ImportError, RuntimeError, ValueError, TypeError) as exc:
        parser.exit(2, f"guihorizon: {exc}\n")
    except KeyboardInterrupt:
        parser.exit(130, "Interrupted. Inspect the device before continuing.\n")


if __name__ == "__main__":
    raise SystemExit(main())
