"""Run one paired Android task at a time with approval on the host terminal."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable

from guihorizon.actions import Action
from guihorizon.agent import GUIHorizon
from guihorizon.android import AndroidDevice
from guihorizon.memory import TaskState, TaskUpdate
from guihorizon.sandbox import run_demo
from guihorizon.skills import Observation
from guihorizon.telemetry import DISPATCHED, RunEvent
from guihorizon_llm.options import add_model_options, load_predictor, validate_model_options

from .service import DEMO_TASK, TaskInbox, serve

Review = Callable[[Action, Observation], bool | TaskUpdate]


def configure(parser: argparse.ArgumentParser) -> None:
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--demo", action="store_true", help="Only run the fixed synthetic task")
    target.add_argument("--device", metavar="SERIAL", help="Pin one authorized ADB device")
    add_model_options(parser, required=False)
    parser.add_argument("--adb", default="adb")
    parser.add_argument("--port", type=int, default=8765, help="Loopback port on this computer")
    parser.add_argument("--max-steps", type=int, default=20)


def _review_task(task: str) -> bool:
    print("Task from phone:", json.dumps(task, ensure_ascii=False), file=sys.stderr)
    print(
        "Switch to the target app and inspect the screen. "
        "Type START to begin reviewing actions: ",
        file=sys.stderr,
        end="",
        flush=True,
    )
    return sys.stdin.readline().strip() == "START"


def process_next(
    inbox: TaskInbox,
    *,
    agent: GUIHorizon | None,
    device: AndroidDevice | None,
    review: Review,
    max_steps: int,
) -> bool:
    """A request grants no input authority. Only the local terminal can grant it."""
    job = inbox.take(timeout=0.25)
    if job is None:
        return False
    steps = 0
    state = None

    def progress(event: RunEvent) -> None:
        nonlocal steps
        if event.phase == "execution" and event.outcome in DISPATCHED:
            steps += 1
            inbox.update(job.id, status="running", steps=steps)

    def fail(reason: str) -> None:
        # Telemetry is optional. TaskState records successful sends before capture.
        sent = state.executed if state is not None else steps
        inbox.update(job.id, status="failed", steps=sent, reason=reason)

    try:
        if inbox.mode == "demo":
            if job.task != DEMO_TASK or agent is not None or device is not None:
                raise ValueError("Incompatible synthetic task.")
            inbox.update(job.id, status="running")
            result = run_demo(max_steps=max_steps, on_event=progress).result
        else:
            if inbox.mode != "device" or agent is None or device is None or job.task == DEMO_TASK:
                raise ValueError("Missing device or invalid task.")
            if not _review_task(job.task):
                inbox.update(job.id, status="declined", reason="declined")
                return True
            inbox.update(job.id, status="running")
            state = TaskState(job.task)
            result = agent.run(
                state,
                device=device,
                max_steps=max_steps,
                dry_run=False,
                confirm=review,
                on_event=progress,
            )
        # Model STOP ends the request; only a separate goal check can verify success.
        if result.reason in {"verified", "model_stop"}:
            status = "completed"
        elif result.reason == "declined":
            status = "declined"
        else:
            status = "failed"
        inbox.update(job.id, status=status, steps=result.steps, reason=result.reason)
    except KeyboardInterrupt:
        fail("interrupted")
        raise
    except Exception:
        fail("internal_error")
        print(
            "Task stopped. Inspect the current screen before submitting another task.",
            file=sys.stderr,
        )
    return True


def start(args: argparse.Namespace, review: Review) -> int:
    if not 1 <= args.port <= 65535 or args.max_steps < 1:
        raise ValueError("Choose a valid port and a positive planning budget.")
    validate_model_options(args, demo=args.demo)
    if args.demo:
        device = agent = None
    else:
        if not args.device or not sys.stdin.isatty():
            raise ValueError("Device mode requires a serial and an interactive terminal.")
        if args.api_model is not None and (args.api_port or 8000) == args.port:
            raise ValueError("Use different ports for the task server and the vision model.")
        device = AndroidDevice(args.device, adb=args.adb)
        agent = GUIHorizon(load_predictor(args))
    inbox = TaskInbox("demo" if args.demo else "device")
    with serve(inbox, port=args.port) as server:
        print(f"Pairing code: {inbox.code}", flush=True)
        print(f"Mode: {inbox.mode} | local port: {server.server_port} | Ctrl+C to stop", flush=True)
        try:
            while True:
                process_next(
                    inbox, agent=agent, device=device, review=review, max_steps=args.max_steps
                )
        except KeyboardInterrupt:
            return 0
