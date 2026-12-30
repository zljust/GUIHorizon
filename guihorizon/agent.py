"""Supervised interaction loop with fresh observations and bounded recovery."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from PIL.Image import Image

from guihorizon_llm.qwen import QwenPredictor

from .actions import Action, parse_action
from .android import AndroidDevice, AndroidError, InputRejectedError, StaleScreenError
from .experience import SkillMemory
from .memory import TaskState, TaskUpdate, private_file
from .skills import Observation, Skill, SkillRegistry
from .telemetry import RunEvent

log = logging.getLogger(__name__)


class Predictor(Protocol):
    def predict_raw(
        self, screenshot: str | Path | Image, instruction: str, history: list[dict[str, Any]]
    ) -> str: ...


class Device(Protocol):
    serial: str

    def screenshot(self) -> Image: ...
    def execute(self, action: Action, *, expected_size: tuple[int, int]) -> None: ...


@dataclass(frozen=True)
class RunResult:
    """A stop prediction is distinct from a goal verified by the host."""

    reason: str
    steps: int
    last_action: Action | None
    state: TaskState


def _binding(serial: str, frame: Image) -> str:
    digest = hashlib.sha256(f"{serial}|{frame.mode}|{frame.size}".encode())
    digest.update(frame.tobytes())
    return digest.hexdigest()


def _capture(device: Device) -> Image:
    try:
        return device.screenshot()
    except (AndroidError, OSError):
        log.warning("Screen capture failed. Retrying once.")
        return device.screenshot()


class _Observer:
    """Isolate telemetry failures from approval, dispatch and task state."""

    def __init__(self, callback: Callable[[RunEvent], None] | None) -> None:
        self.callback = callback
        self.step = 0
        self.version = 1
        self.source: str | None = None
        self.kind: str | None = None
        self.phase = "termination"
        self.started = time.perf_counter()

    def begin(self, phase: str) -> None:
        self.phase = phase
        self.started = time.perf_counter()

    def approved(self, elapsed_ms: float) -> None:
        # Deliver approval only after the screen has been sampled again.
        if self.callback is None:
            return
        self._deliver(
            RunEvent(
                "approval", self.step, self.version, self.source, self.kind, "approved", elapsed_ms
            )
        )

    def emit(self, outcome: str) -> None:
        if self.callback is None:
            return
        final = self.phase == "termination"
        event = RunEvent(
            self.phase,
            self.step,
            self.version,
            None if final else self.source,
            None if final else self.kind,
            outcome,
            (time.perf_counter() - self.started) * 1000,
        )
        self.phase = "termination"
        self._deliver(event)

    def _deliver(self, event: RunEvent) -> None:
        try:
            self.callback(event)
        except Exception:
            self.callback = None
            log.warning("Event observer disabled after an error.")

    @contextmanager
    def monitor(self) -> Iterator[None]:
        try:
            yield
        except (Exception, KeyboardInterrupt) as exc:
            if self.phase != "termination":
                self.emit("error")
            self.begin("termination")
            self.emit("interrupted" if isinstance(exc, KeyboardInterrupt) else "error")
            raise


class GUIHorizon:
    """Predict one action or supervise an interactive Android task."""

    def __init__(self, predictor: Predictor, *, skills: Iterable[Skill] = ()) -> None:
        self.predictor = predictor
        self.skills = SkillRegistry(skills)

    @classmethod
    def from_pretrained(
        cls,
        model_path: str | Path,
        *,
        base_model: str | Path | None = None,
        device: str = "auto",
        dtype: str = "auto",
        max_new_tokens: int = 384,
        skills: Iterable[Skill] = (),
    ) -> GUIHorizon:
        predictor = QwenPredictor.from_pretrained(
            model_path,
            base_model=base_model,
            device=device,
            dtype=dtype,
            max_new_tokens=max_new_tokens,
        )
        return cls(predictor, skills=skills)

    def predict(
        self,
        screenshot: str | Path | Image,
        instruction: str,
        history: Iterable[Action] = (),
    ) -> Action:
        """Run the model once without contacting a device."""
        previous = [a.to_history() for a in history]
        raw = self.predictor.predict_raw(screenshot, instruction, previous)
        return parse_action(raw)

    def run(
        self,
        task: str | TaskState,
        *,
        device_id: str | None = None,
        device: Device | None = None,
        adb: str = "adb",
        max_steps: int = 20,
        dry_run: bool = True,
        confirm: Callable[[Action, Observation], bool | TaskUpdate] | None = None,
        goal: Callable[[Observation], bool] | None = None,
        experience: SkillMemory | None = None,
        trace_path: str | Path | None = None,
        settle_seconds: float = 0.5,
        on_event: Callable[[RunEvent], None] | None = None,
    ) -> RunResult:
        """Preview by default. Each live step requires a fresh affirmative callback.

        Return a TaskUpdate from confirm to replan without approving this action.
        max_steps bounds planning rounds, including invalid outputs and stale
        proposals. On ambiguous dispatch errors inspect the device before starting
        a new task. Device writes are never retried by this loop.
        """
        if experience is not None and not isinstance(experience, SkillMemory):
            raise TypeError("experience must be a SkillMemory.")
        if on_event is not None and not callable(on_event):
            raise TypeError("on_event must be callable.")
        if type(max_steps) is not int or max_steps < 1:
            raise ValueError("max_steps must be a positive integer.")
        if not math.isfinite(settle_seconds) or not 0 <= settle_seconds <= 60:
            raise ValueError("settle_seconds must be between 0 and 60.")
        if type(dry_run) is not bool or (not dry_run and not callable(confirm)):
            raise ValueError("Live runs require a per-action confirmation callback.")
        if device is not None and device_id is not None:
            raise ValueError("Select a device object or an ADB serial, not both.")
        state = task if isinstance(task, TaskState) else TaskState(task)
        if state.uncertain:
            raise ValueError("Inspect the device after an uncertain action. Start a new task.")
        target = device if device is not None else AndroidDevice(device_id, adb=adb)
        validate_action = getattr(target, "validate_action", None)
        episode = experience.begin() if experience is not None else None
        episode_task = (state.version, state.instruction)
        start = state.executed
        last = None
        seen: set[tuple[str, Action]] = set()
        model_only = False
        invalid = 0
        observer = _Observer(on_event)
        observer.version = state.version
        with observer.monitor():
            frame = _capture(target)
        key = _binding(target.serial, frame)
        if state.binding is not None and state.binding != key:
            raise ValueError(
                "Device or screen differs from snapshot. Inspect and start a new task."
            )
        state.binding = key

        def observe() -> Observation:
            return Observation(state.instruction, frame.copy(), tuple(state.history), state.version)

        def reached(view: Observation) -> bool:
            return (
                goal is not None
                and goal(view) is True
                and (state.version, state.instruction) == (view.version, view.instruction)
            )

        def finish(reason: str) -> RunResult:
            if (
                reason == "verified"
                and episode is not None
                and episode_task == (state.version, state.instruction)
            ):
                episode.commit()
            observer.begin("termination")
            observer.version = state.version
            observer.emit(reason)
            log.info("Run ended with %s after %d inputs", reason, state.executed - start)
            return RunResult(reason, state.executed - start, last, state)

        sink = private_file(trace_path) if trace_path is not None else nullcontext()
        with observer.monitor(), sink as trace:
            for step in range(1, max_steps + 1):
                before = observe()
                rotation = getattr(target, "observation_rotation", None)
                if experience is not None and episode_task != (before.version, before.instruction):
                    # This covers revisions both at approval and between planning rounds.
                    episode = experience.begin()
                    episode_task = (before.version, before.instruction)
                if reached(before):
                    return finish("verified")
                observer.step, observer.version = step, before.version
                observer.kind = None
                observer.begin("prediction")
                learned = episode.skill if episode is not None else None
                plan = None if model_only else self.skills.select(before, learned=learned)
                source = "skill" if plan else "model"
                observer.source = source
                try:
                    last = (
                        plan.action
                        if plan
                        else self.predict(frame, before.instruction, before.history)
                    )
                except ValueError:
                    observer.emit("invalid_action")
                    invalid += 1
                    last = None
                    log.warning("Invalid model output at step %d.", step)
                    if invalid >= 2 or step == max_steps:
                        return finish("invalid_action")
                    frame = _capture(target)
                    state.binding = _binding(target.serial, frame)
                    continue
                invalid = 0
                observer.kind = last.kind
                observer.emit("proposed")
                log.info("Step %d proposed %s via %s", step, last.kind, source)
                if last.kind == "stop":
                    return finish("model_stop" if goal is None else "unverified_stop")
                if dry_run:
                    observer.begin("approval")
                    observer.emit("preview")
                    return finish("preview")
                if last.kind != "wait" and (state.binding, last) in seen:
                    return finish("repeated_action")
                observer.begin("approval")
                decision = confirm(last, before)
                if isinstance(decision, TaskUpdate):
                    state.apply_update(decision)
                elif decision is not True:
                    observer.emit("declined")
                    return finish("declined")

                # An update never authorizes input. The version check below also
                # catches callers revising the state directly during confirmation.
                fresh = _capture(target)
                current = _binding(target.serial, fresh)
                if (
                    current != state.binding
                    or (state.version, state.instruction) != (before.version, before.instruction)
                    or rotation != getattr(target, "observation_rotation", None)
                ):
                    observer.emit("stale")
                    frame, state.binding = fresh, current
                    log.info("Discarded stale approval. Replanning.")
                    if step == max_steps:
                        return finish("stale")
                    continue

                # Keep the observation-to-input interval free of observer callbacks.
                approval_ms = (time.perf_counter() - observer.started) * 1000
                observer.begin("execution")
                # Local rejections cannot have changed the device. Custom transports
                # without a preflight hook keep the original execute-only contract.
                if validate_action is not None:
                    validate_action(last)
                state.uncertain = True
                try:
                    target.execute(last, expected_size=fresh.size)
                except StaleScreenError:
                    # No input was dispatched. Discard the proposal and its approval.
                    state.uncertain = False
                    observer.begin("approval")
                    observer.emit("stale")
                    frame = _capture(target)
                    state.binding = _binding(target.serial, frame)
                    if step == max_steps:
                        return finish("stale")
                    continue
                except InputRejectedError:
                    state.uncertain = False
                    raise
                seen.add((current, last))
                state.record(last)
                try:
                    if settle_seconds:
                        time.sleep(settle_seconds)
                    frame = _capture(target)
                    state.binding = _binding(target.serial, frame)
                except (Exception, KeyboardInterrupt):
                    # Acknowledged input must count even if its effect is unknown.
                    observer.approved(approval_ms)
                    observer.emit("unobserved")
                    raise
                state.uncertain = False
                after = observe()
                verified = plan.verified(before, after) if plan else None
                if episode is not None and goal is not None:
                    episode.record(before, last, after, predicted=plan is None)
                if verified is False:
                    model_only = True
                    log.warning("Unverified skill effect. Disabling skills for this run.")
                observer.approved(approval_ms)
                observer.emit(
                    "executed"
                    if plan is None
                    else ("skill_verified" if verified else "skill_failed")
                )
                if trace is not None:
                    event = {
                        "step": step,
                        "version": before.version,
                        "source": source,
                        "kind": last.kind,
                        "screen_changed": state.binding != current,
                        "skill_verified": verified,
                    }
                    trace.write(json.dumps(event) + "\n")
                    trace.flush()
                if step == max_steps and reached(after):
                    return finish("verified")
        return finish("step_limit")
