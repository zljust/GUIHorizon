"""Verified visual transition memory for a single, caller-defined workflow.

Only the host's goal check can admit evidence. A retrieved route is a forecast,
never a queue of inputs. Every step needs a new observation and authorization.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from .actions import Action
from .android.adb import pixel_index
from .memory import private_file
from .skills import Bindings, Observation, Skill
from .visual import controls, signature

_CAPACITY = 1024
_MAX_BYTES = 1_000_000
_CONFIRMATIONS = 2
_MAX_FAILURES = 65535


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _identifier(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


@dataclass(frozen=True)
class Transition:
    """A page-local click and its expected effect, independent of pixel position."""

    task: str
    page: str
    anchor: str
    effect: str
    # Pixel offsets inside the detected icon, never absolute screen coordinates.
    u: int
    v: int
    confirmations: int = 1
    failures: int = 0

    @property
    def key(self) -> tuple[str, str]:
        return self.task, self.page

    @property
    def ready(self) -> bool:
        return self.confirmations == _CONFIRMATIONS

    def __post_init__(self) -> None:
        if (
            not all(_identifier(v) for v in (self.task, self.page, self.anchor, self.effect))
            or self.page == self.effect
            or any(type(n) is not int or not 0 <= n < 4096 for n in (self.u, self.v))
            or type(self.confirmations) is not int
            or not 0 <= self.confirmations <= _CONFIRMATIONS
            or type(self.failures) is not int
            or not 0 <= self.failures <= _MAX_FAILURES
            or (not self.confirmations and not self.failures)
        ):
            raise ValueError("Invalid visual transition.")


class SkillMemory:
    """Local, single-writer memory. Use a separate scope per app and workflow."""

    def __init__(self, *, scope: str) -> None:
        if not isinstance(scope, str) or not scope.strip() or len(scope) > 256:
            raise ValueError("Provide a non-empty skill scope of at most 256 characters.")
        self._scope = _digest(scope)
        self._edges: dict[tuple[str, str], Transition] = {}

    def begin(self) -> Episode:
        return Episode(self)

    def summary(self) -> dict[str, int]:
        edges = self._edges.values()
        return {
            "ready": sum(e.ready for e in edges),
            "candidates": sum(e.confirmations == 1 for e in edges),
            "quarantined": sum(e.confirmations == 0 for e in edges),
            "failures": sum(e.failures for e in edges),
        }

    def plan(self, view: Observation, *, limit: int = 16) -> tuple[Transition, ...]:
        """Follow verified edges from this page. Abstain on a cyclic route."""
        if type(limit) is not int or not 1 <= limit <= 64:
            raise ValueError("A route can contain 1 to 64 transitions.")
        task, page = _digest(view.instruction), signature(view.screen)
        seen = {page}
        route = []
        for _ in range(limit):
            edge = self._edges.get((task, page))
            if edge is None or not edge.ready:
                break
            if edge.effect in seen:
                return ()
            route.append(edge)
            page = edge.effect
            seen.add(page)
        return tuple(route)

    def _withdraw(self, edge: Transition) -> None:
        if self._edges.get(edge.key) == edge:
            self._edges[edge.key] = replace(
                edge, confirmations=0, failures=min(edge.failures + 1, _MAX_FAILURES)
            )

    def _admit(self, vote: Transition) -> None:
        old = self._edges.get(vote.key)
        if old is None:
            if len(self._edges) < _CAPACITY:
                self._edges[vote.key] = vote
        elif (old.anchor, old.effect, old.u, old.v) == (vote.anchor, vote.effect, vote.u, vote.v):
            self._edges[vote.key] = replace(
                old, confirmations=min(_CONFIRMATIONS, old.confirmations + 1)
            )
        else:
            # A contradictory demonstration starts a new probation period.
            self._edges[vote.key] = replace(
                vote, failures=min(_MAX_FAILURES, old.failures + int(old.confirmations > 0))
            )

    def save(self, path: str | Path) -> None:
        """Write a new JSON snapshot. Even hashed metadata should be kept private."""
        rows = [asdict(self._edges[k]) for k in sorted(self._edges)]
        with private_file(path) as stream:
            json.dump({"schema": 1, "scope": self._scope, "edges": rows}, stream)

    @classmethod
    def load(cls, path: str | Path, *, scope: str) -> SkillMemory:
        """Load trusted local data only. No Python callbacks are deserialized."""
        result = cls(scope=scope)
        with Path(path).open("rb") as stream:
            raw = stream.read(_MAX_BYTES + 1)
        if len(raw) > _MAX_BYTES:
            raise ValueError("Skill snapshot too large.")
        try:
            data = json.loads(raw.decode("utf-8"))
            if (
                not isinstance(data, dict)
                or set(data) != {"schema", "scope", "edges"}
                or type(data["schema"]) is not int
                or data["schema"] != 1
                or data["scope"] != result._scope
                or not isinstance(data["edges"], list)
                or len(data["edges"]) > _CAPACITY
            ):
                raise ValueError("Invalid skill snapshot or scope mismatch.")
            for row in data["edges"]:
                if (
                    not isinstance(row, dict)
                    or row.keys() != Transition.__dataclass_fields__.keys()
                ):
                    raise ValueError("Invalid skill snapshot entry.")
                edge = Transition(**row)
                if edge.key in result._edges:
                    raise ValueError("Duplicate skill entry.")
                result._edges[edge.key] = edge
        except (TypeError, RecursionError, UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError("Invalid skill snapshot.") from exc
        return result


class Episode:
    """Collect at most one vote per context in a verified run, without self-training."""

    def __init__(self, memory: SkillMemory) -> None:
        self.memory = memory
        self._votes: dict[tuple[str, str], Transition | None] = {}
        self._trail: list[tuple[str, str]] = []
        self.skill = Skill(
            "visual-transition",
            self._match,
            lambda b: Action("tap", x=b["x"], y=b["y"]),
            self._verify,
        )

    def _match(self, view: Observation) -> Bindings | None:
        route = self.memory.plan(view)
        if not route:
            return None
        first = route[0]
        box = controls(view.screen).get(first.anchor)
        if box is None:
            return None
        left, top, right, bottom = box
        x, y = left + first.u, top + first.v
        if x >= right or y >= bottom:
            return None
        # Aim at the center of the demonstrated pixel in the relocated control.
        return {
            "edge": first,
            "x": (x + 0.5) / view.screen.width,
            "y": (y + 0.5) / view.screen.height,
        }

    def _verify(self, before: Observation, after: Observation, binding: Bindings) -> bool:
        edge = binding["edge"]
        if (
            before.version == after.version
            and before.instruction == after.instruction
            and signature(after.screen) == edge.effect
        ):
            return True
        self.memory._withdraw(edge)
        return False

    def record(
        self, before: Observation, action: Action, after: Observation, *, predicted: bool = True
    ) -> None:
        """Erase detours for all sources. Only predictor taps can contribute votes."""
        if before.version != after.version or before.instruction != after.instruction:
            return
        task = _digest(before.instruction)
        page, effect = signature(before.screen), signature(after.screen)
        if page == effect:
            return

        # A -> B -> ... -> A is not evidence for leaving A via B. Include
        # non-tap actions and registered skills when detecting a return.
        if page and len(self._trail) < _CAPACITY:
            self._trail.append((task, page))
        if effect and (task, effect) in self._trail:
            start = self._trail.index((task, effect))
            for key in self._trail[start:]:
                self._votes.pop(key, None)
            del self._trail[start:]
            return
        if not predicted or action.kind != "tap" or not page or not effect:
            return
        w, h = before.screen.size
        x, y = pixel_index(action.x, w), pixel_index(action.y, h)
        matches = [
            (key, x - left, y - top)
            for key, (left, top, right, bottom) in controls(before.screen).items()
            if left <= x < right and top <= y < bottom
        ]
        if len(matches) != 1:
            return
        anchor, u, v = matches[0]
        vote = Transition(task, page, anchor, effect, u, v)
        if vote.key in self._votes:
            if self._votes[vote.key] != vote:
                self._votes[vote.key] = None
        elif len(self._votes) < _CAPACITY:
            self._votes[vote.key] = vote

    def commit(self) -> None:
        """Called by the execution loop only when an independent goal check passes."""
        for key, vote in self._votes.items():
            if vote is not None:
                self.memory._admit(vote)
            elif key in self.memory._edges:
                self.memory._withdraw(self.memory._edges[key])
        self._votes.clear()
        self._trail.clear()
