"""Command line for local prediction and supervised ADB execution."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import asdict
from pathlib import Path

from .actions import Action
from .agent import GUIHorizon
from .android import AndroidDevice
from .host import configure as configure_service
from .host import start as start_service
from .memory import TaskState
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
    common.add_argument("--model", required=True, type=Path, help="Local adapter or model folder")
    common.add_argument("--base-model", type=Path, help="Local base model for the adapter")
    common.add_argument("--compute", default="auto", help="auto, cpu, cuda or cuda:N")
    common.add_argument(
        "--dtype", choices=["auto", "float32", "float16", "bfloat16"], default="auto"
    )
    common.add_argument("--max-new-tokens", type=int, default=384)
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
    return parser


def _approve(action: Action, view: Observation) -> bool:
    print(
        f"Check the device ({view.screen.width}x{view.screen.height}). "
        "Refuse payments, sends, deletions, orders and account changes.",
        file=sys.stderr,
    )
    print(json.dumps(asdict(action), ensure_ascii=True), file=sys.stderr)
    print("Type EXECUTE to allow this one action: ", file=sys.stderr, end="", flush=True)
    return sys.stdin.readline().strip() == "EXECUTE"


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
        if args.command == "predict":
            if not args.image.is_file():
                raise FileNotFoundError(f"Screenshot not found: {args.image}")
        else:
            if args.execute and not sys.stdin.isatty():
                raise ValueError("--execute requires an interactive terminal.")
            if args.max_steps < 1:
                raise ValueError("--max-steps must be positive.")
            state = TaskState.load(args.resume) if args.resume else TaskState(args.task)
            if args.save_state and (args.save_state.exists() or args.save_state.is_symlink()):
                raise ValueError("Choose a new file for --save-state.")
            target = AndroidDevice(args.device, adb=args.adb)
        agent = GUIHorizon.from_pretrained(
            args.model,
            base_model=args.base_model,
            device=args.compute,
            dtype=args.dtype,
            max_new_tokens=args.max_new_tokens,
        )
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
        )
        if args.save_state:
            result.state.save(args.save_state)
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
