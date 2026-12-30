"""Bounded runtime events and in-memory analysis for supervised Android runs."""

from __future__ import annotations

import math
import sys
from collections import Counter
from dataclasses import dataclass

_KINDS = {"tap", "long_press", "swipe", "type", "back", "home", "wait", "stop", "launch"}
DISPATCHED = frozenset({"executed", "skill_verified", "skill_failed", "unobserved"})
_OUTCOMES = {
    "prediction": {"proposed", "invalid_action", "fallback", "error"},
    "approval": {"approved", "declined", "stale", "preview", "error"},
    "execution": DISPATCHED | {"error"},
    "termination": {
        "verified",
        "preview",
        "declined",
        "model_stop",
        "unverified_stop",
        "repeated_action",
        "stale",
        "step_limit",
        "invalid_action",
        "error",
        "interrupted",
    },
}


@dataclass(frozen=True, slots=True)
class RunEvent:
    """One phase result. Only termination can precede the first planning round."""

    phase: str
    step: int
    version: int
    source: str | None = None
    kind: str | None = None
    outcome: str | None = None
    elapsed_ms: float = 0.0

    def __post_init__(self) -> None:
        # Use exact scalar types and never echo rejected input into diagnostics.
        if type(self.phase) is not str or self.phase not in _OUTCOMES:
            raise ValueError("Unknown event phase.")
        minimum = 0 if self.phase == "termination" else 1
        if type(self.step) is not int or self.step < minimum:
            raise ValueError("Invalid planning round.")
        if type(self.version) is not int or self.version < 1:
            raise ValueError("Invalid task version.")
        for value, allowed in (
            (self.source, {"model", "skill"}),
            (self.kind, _KINDS),
            (self.outcome, _OUTCOMES[self.phase]),
        ):
            if value is not None and (type(value) is not str or value not in allowed):
                raise ValueError("Unsupported event label for this phase.")
        if (
            type(self.elapsed_ms) not in (int, float)
            or not 0 <= self.elapsed_ms <= sys.float_info.max
        ):
            raise ValueError("Elapsed milliseconds must be finite and nonnegative.")


class RunMetrics:
    """Consume one ordered stream of events, retaining only aggregate counters.

    Predictions include invalid outputs and failed attempts. Policy time covers
    prediction alone. Dispatches count even when a skill's effect is unverified.
    A replan requires a new prediction after a stale approval or invalid output.
    A failed skill counts as one fallback when the runtime disables skills.
    """

    def __init__(self) -> None:
        self._predictions: Counter[str] = Counter(model=0, skill=0)
        self._executions: Counter[str] = Counter(model=0, skill=0)
        self._policy_ms = {"model": 0.0, "skill": 0.0}
        self._replans = 0
        self._pending_replan = False
        self._fallbacks = 0
        self._stop_reasons: Counter[str] = Counter()

    def __call__(self, event: RunEvent) -> None:
        if type(event) is not RunEvent:
            raise TypeError("Expected a RunEvent.")
        source = event.source or "unspecified"
        if event.phase == "prediction":
            total = self._policy_ms.get(source, 0.0) + event.elapsed_ms
            if not math.isfinite(total):
                raise ValueError("Accumulated prediction time is too large.")
            self._policy_ms[source] = total
            self._predictions[source] += 1
            self._replans += int(self._pending_replan)
            self._pending_replan = event.outcome == "invalid_action"
            self._fallbacks += int(event.outcome == "fallback")
        elif event.phase == "approval":
            self._pending_replan = event.outcome == "stale"
        elif event.phase == "execution":
            if event.outcome in DISPATCHED:
                self._executions[source] += 1
            self._fallbacks += int(event.outcome == "skill_failed")
        elif event.phase == "termination":
            self._pending_replan = False
            self._stop_reasons[event.outcome or "unspecified"] += 1

    def summary(self) -> dict[str, int | dict[str, int] | dict[str, float]]:
        """Return a detached JSON-ready snapshot. Missing labels use 'unspecified'."""
        return {
            "predictions": dict(self._predictions),
            "executions": dict(self._executions),
            "policy_ms": self._policy_ms.copy(),
            "replans": self._replans,
            "fallbacks": self._fallbacks,
            "stop_reasons": dict(self._stop_reasons),
        }
