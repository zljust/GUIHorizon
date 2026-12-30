"""Validated host actions and the model's single-object wire format."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from typing import Any

_NAMES = {
    "CLICK": "tap",
    "LONG_PRESS": "long_press",
    "SWIPE": "swipe",
    "TYPE": "type",
    "KEY_BACK": "back",
    "KEY_HOME": "home",
    "WAIT": "wait",
    "STOP": "stop",
}
_NATIVE = {kind: wire for wire, kind in _NAMES.items()}
_DEFAULT_SECONDS = {"wait": 1.0, "long_press": 0.8, "swipe": 0.35}


def _valid_number(value: object, upper: float) -> bool:
    return type(value) in (float, int) and 0 <= value <= upper and math.isfinite(value)


def _unit_pair(value: Any) -> tuple[float, float]:
    if (
        not isinstance(value, list)
        or len(value) != 2
        or not all(_valid_number(v, 1000) for v in value)
    ):
        raise ValueError("Expected two coordinates between 0 and 1000.")
    return value[0] / 1000, value[1] / 1000


def _native(value: float) -> int | float:
    scaled = value * 1000
    return round(scaled) if scaled.is_integer() else scaled


@dataclass(frozen=True)
class Action:
    """Point coordinates are fractions of the screen. Durations are seconds."""

    kind: str
    x: float | None = None
    y: float | None = None
    x2: float | None = None
    y2: float | None = None
    text: str = ""
    duration: float | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.kind, str) or self.kind not in (*_NATIVE, "launch"):
            raise ValueError("Unknown action.")
        points = (self.x, self.y, self.x2, self.y2)
        count = {"tap": 2, "long_press": 2, "swipe": 4}.get(self.kind, 0)
        if not all(_valid_number(p, 1) for p in points[:count]) or any(
            p is not None for p in points[count:]
        ):
            raise ValueError("Incorrect point count or coordinates outside [0, 1].")
        if not isinstance(self.text, str) or bool(self.text) != (self.kind in {"launch", "type"}):
            raise ValueError("Only type and launch require nonempty text.")
        if len(self.text) > 4096 or "\x00" in self.text:
            raise ValueError("Invalid text payload.")
        self.text.encode("utf-8")
        if self.kind == "launch" and not re.fullmatch(
            r"[A-Za-z]\w*(?:\.[A-Za-z]\w*)+", self.text, re.ASCII
        ):
            raise ValueError("Invalid Android package name.")
        if self.kind in _DEFAULT_SECONDS:
            if self.duration is None:
                object.__setattr__(self, "duration", _DEFAULT_SECONDS[self.kind])
            elif not _valid_number(self.duration, 10) or self.duration == 0:
                raise ValueError("Duration must be in (0, 10] seconds.")
        elif self.duration is not None:
            raise ValueError("This action does not accept a duration.")

    def to_history(self) -> dict[str, Any]:
        """Serialize a completed step. Launch is a host-only extension."""
        item: dict[str, Any] = {"action": _NATIVE.get(self.kind, "LAUNCH")}
        if self.x is not None:
            item["touch_coord"] = [_native(float(self.x)), _native(float(self.y))]
        if self.x2 is not None:
            item["lift_coord"] = [_native(float(self.x2)), _native(float(self.y2))]
        if self.text:
            item["text"] = self.text
        return item


def _unique(fields: list[tuple[str, Any]]) -> dict[str, Any]:
    obj = dict(fields)
    if len(obj) != len(fields):
        raise ValueError("Duplicate action field.")
    return obj


def parse_action(raw: str) -> Action:
    """Fail closed on multiple actions, unknown fields or an unsuccessful STOP."""
    if not isinstance(raw, str) or len(raw) > 32768:
        raise ValueError("Expected a short JSON action.")
    try:
        obj = json.loads(raw, object_pairs_hook=_unique)
    except (json.JSONDecodeError, RecursionError):
        raise ValueError("Expected one JSON action.") from None
    if not isinstance(obj, dict) or not isinstance(obj.get("action"), str):
        raise ValueError("Missing action name.")
    kind = _NAMES.get(obj.pop("action"))
    if kind is None:
        raise ValueError("Unsupported model action.")
    params: dict[str, Any] = {}
    if kind in {"tap", "long_press", "swipe"}:
        params["x"], params["y"] = _unit_pair(obj.pop("touch_coord", None))
    if kind == "swipe":
        params["x2"], params["y2"] = _unit_pair(obj.pop("lift_coord", None))
    if kind == "type":
        params["text"] = obj.pop("text", None)
    if kind == "stop" and obj.pop("status", "success") != "success":
        raise ValueError("Model did not report success.")
    if obj:
        raise ValueError("Unexpected action fields.")
    return Action(kind, **params)
