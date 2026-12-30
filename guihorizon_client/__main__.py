"""Pair interactively, submit one task and observe it until the deadline."""

from __future__ import annotations

import argparse
import sys
import warnings
from getpass import GetPassWarning, getpass
from time import monotonic, sleep

from .http import DEMO_TASK, TaskClient, TaskClientError, TaskClientTimeout


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--demo", action="store_true", help="Use the fixed synthetic task")
    choice.add_argument("--task", help="One device task. Do not put private data in shell history.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--timeout", type=float, default=120, help="Overall wait in seconds")
    args = parser.parse_args(argv)
    if not 0 < args.timeout <= 86400 or not 1 <= args.port <= 65535:
        parser.error("Choose a port in [1, 65535] and a timeout in (0, 86400].")
    task = DEMO_TASK if args.demo else args.task
    if not args.demo and task.strip() == DEMO_TASK:
        parser.error("Use --demo for the fixed synthetic task.")
    try:
        # Treat getpass's echoing fallback as a failure, including on a piped stdin.
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            code = getpass("Pairing code: ")
        deadline = monotonic() + args.timeout

        def client() -> TaskClient:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError
            return TaskClient(code, port=args.port, timeout=min(5.0, remaining))

        expected = "demo" if args.demo else "device"
        if client().health()["mode"] != expected:
            raise TaskClientError("The receiver mode does not match the requested task.")
        job = client().submit(task)
        print(f"Task {job['id']} pending", flush=True)
        if not args.demo:
            print(
                "Switch to the target app. Confirm START and review each action on the host.",
                flush=True,
            )
        last = ("pending", 0)
        while True:
            state = client().status(job["id"])
            status, steps = state["status"], state["steps"]
            if (
                state["mode"] != expected
                or steps < last[1]
                or (last[0] == "running" and status == "pending")
            ):
                raise TaskClientError("Inconsistent task progress.")
            if (status, steps) != last:
                print(f"{status} | {steps} steps | {state['reason'] or '-'}", flush=True)
                last = (status, steps)
            if status not in ("pending", "running"):
                if state["reason"] == "model_stop":
                    print("Inspect the device to verify the outcome.")
                return 0 if status == "completed" else 1
            sleep(max(0, min(0.5, deadline - monotonic())))
    except (TaskClientTimeout, TimeoutError):
        print(
            "Timed out. Check the host before resubmitting. No task was cancelled.",
            file=sys.stderr,
        )
        return 124
    except (GetPassWarning, EOFError, OSError):
        print("A terminal with hidden input is required for pairing.", file=sys.stderr)
    except KeyboardInterrupt:
        print("Stopped waiting. Check the host for any active task.", file=sys.stderr)
        return 130
    except (TaskClientError, ValueError) as exc:
        print(str(exc), "Check the host before resubmitting.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
