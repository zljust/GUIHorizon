"""Trusted, one-action visual skills with explicit binding and verification."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from itertools import chain
from typing import Any

from PIL.Image import Image

from .actions import Action

log = logging.getLogger(__name__)
Bindings = dict[str, Any]


@dataclass(frozen=True)
class Observation:
    instruction: str
    screen: Image
    history: tuple[Action, ...]
    version: int


@dataclass(frozen=True)
class Skill:
    """A match returns bound parameters or None. Verify checks the next screen."""

    name: str
    match: Callable[[Observation], Bindings | None]
    propose: Callable[[Bindings], Action]
    verify: Callable[[Observation, Observation, Bindings], bool]


@dataclass(frozen=True)
class Proposal:
    skill: Skill
    params: Bindings
    action: Action

    def verified(self, before: Observation, after: Observation) -> bool:
        try:
            return self.skill.verify(before, after, self.params) is True
        except Exception:
            log.warning("Skill verification failed. Returning control to the model.")
            return False


class SkillRegistry:
    """Load trusted Python objects. Only one unambiguous match can run."""

    def __init__(self, skills: Iterable[Skill] = ()) -> None:
        self._skills: dict[str, Skill] = {}
        self.load(skills)

    def register(self, skill: Skill) -> None:
        if (
            not isinstance(skill, Skill)
            or not isinstance(skill.name, str)
            or not skill.name.strip()
        ):
            raise ValueError("Provide a named skill.")
        if skill.name in self._skills or not all(
            callable(fn) for fn in (skill.match, skill.propose, skill.verify)
        ):
            raise ValueError("Duplicate skill name or invalid skill callbacks.")
        self._skills[skill.name] = skill

    def load(self, skills: Iterable[Skill]) -> None:
        for skill in skills:
            self.register(skill)

    def select(self, view: Observation, *, learned: Skill | None = None) -> Proposal | None:
        found = None
        try:
            for skill in chain(self._skills.values(), (learned,) if learned else ()):
                params = skill.match(view)
                if params is None:
                    continue
                if found is not None or not isinstance(params, dict):
                    log.info("Ambiguous or invalid binding. Using the model.")
                    return None
                found = skill, params
            if found is not None:
                skill, params = found
                action = skill.propose(params)
                if isinstance(action, Action) and action.kind != "stop":
                    return Proposal(skill, params, action)
        except Exception:
            log.warning("Skill selection failed. Using the model.")
        return None
