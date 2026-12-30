"""Bounded per-task context. Saving a local snapshot is always explicit."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TextIO

from .actions import Action


def private_file(path: str | Path) -> TextIO:
    """Create a new local file. Never follow or replace a pre-existing path."""
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    return os.fdopen(fd, "w", encoding="utf-8")


def _check(task: str, constraints: tuple[str, ...]) -> None:
    if not isinstance(task, str) or not task.strip() or len(task) > 4096:
        raise ValueError("Provide a task of 1 to 4096 characters.")
    if (
        not isinstance(constraints, tuple)
        or len(constraints) > 16
        or any(not isinstance(s, str) or not s.strip() or len(s) > 512 for s in constraints)
    ):
        raise ValueError("Use a tuple of up to 16 short constraints.")


@dataclass(frozen=True)
class TaskUpdate:
    """Feedback during review. Only an explicit replacement discards the earlier goal."""

    text: str
    replace_goal: bool = False

    def __post_init__(self) -> None:
        _check(self.text, ())
        if type(self.replace_goal) is not bool:
            raise TypeError("replace_goal must be a boolean.")


@dataclass
class TaskState:
    """Recent dispatched actions, current requirements and the last observed screen."""

    task: str
    constraints: tuple[str, ...] = ()
    history_limit: int = 16
    version: int = field(init=False, default=1)
    executed: int = field(init=False, default=0)
    history: list[Action] = field(init=False, default_factory=list)
    binding: str | None = field(init=False, default=None)
    uncertain: bool = field(init=False, default=False)

    def __post_init__(self) -> None:
        _check(self.task, self.constraints)
        if type(self.history_limit) is not int or not 1 <= self.history_limit <= 64:
            raise ValueError("history_limit must be between 1 and 64.")

    @property
    def instruction(self) -> str:
        return self.task + "".join(f"\n约束：{rule}" for rule in self.constraints)

    def apply_update(self, update: TaskUpdate) -> None:
        """Keep user follow-ups in order and leave constraints and action history intact."""
        if not isinstance(update, TaskUpdate):
            raise TypeError("Expected a TaskUpdate.")
        text = update.text.strip()
        task = text if update.replace_goal else f"{self.task}\n补充要求：{text}"
        self.revise(task)

    def revise(self, task: str, *, constraints: tuple[str, ...] | None = None) -> None:
        """Replace the goal, retaining physical action history and any unchanged rules."""
        rules = self.constraints if constraints is None else constraints
        _check(task, rules)
        self.task, self.constraints = task, rules
        self.version += 1

    def record(self, action: Action) -> None:
        if action.kind == "stop":
            raise ValueError("STOP is a prediction, not an executed input.")
        self.history.append(action)
        del self.history[: -self.history_limit]
        self.executed += 1

    def save(self, path: str | Path) -> None:
        """Snapshot only at a known screen. May contain private task and typed text."""
        if self.uncertain or not self.binding:
            raise ValueError("Cannot checkpoint an unobserved or uncertain device state.")
        with private_file(path) as stream:
            json.dump({"schema": 1, **asdict(self)}, stream, ensure_ascii=False)

    @classmethod
    def load(cls, path: str | Path) -> TaskState:
        """Read a trusted snapshot. The loop checks the actual serial and screen."""
        with Path(path).open(encoding="utf-8") as stream:
            data = json.loads(stream.read(2_000_000))
        try:
            if data["schema"] != 1 or data["uncertain"] is not False:
                raise ValueError("Unsupported or uncertain snapshot.")
            if not isinstance(data["constraints"], list):
                raise ValueError("Invalid constraints.")
            state = cls(data["task"], tuple(data["constraints"]), data["history_limit"])
            state.version, state.executed = data["version"], data["executed"]
            state.binding = data["binding"]
            if (
                type(state.version) is not int
                or state.version < 1
                or type(state.executed) is not int
                or state.executed < 0
                or not isinstance(state.binding, str)
                or len(state.binding) != 64
                or len(data["history"]) != min(state.executed, state.history_limit)
            ):
                raise ValueError("Invalid snapshot state.")
            state.history = [Action(**item) for item in data["history"]]
            if any(a.kind == "stop" for a in state.history):
                raise ValueError("Invalid action history.")
            return state
        except (KeyError, TypeError) as exc:
            raise ValueError("Malformed task snapshot.") from exc
