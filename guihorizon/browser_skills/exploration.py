"""Learn table-editing programs from visible drafts and binary feedback.

The caller runs every probe on a fresh, isolated copy of the same page.
Neither the task oracle nor a reference draft is an input to the learner.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from itertools import combinations
from typing import NamedTuple

N = re.compile(r"[0-9]+")
FIELD = re.compile(r"([^0-9]*)([0-9]+)([^0-9]*)")
ACTIONS = frozenset(("重置", "复核", "返回事务中心"))


def canonical(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


@dataclass(frozen=True)
class Grid:
    title: str
    shape: str
    keys: tuple[str, ...]
    filled: tuple[str, ...]
    cells: tuple[tuple, ...]
    toggles: bool
    label_column: bool

    @classmethod
    def from_screen(cls, text: str, labels):
        """Parse a title, a 当前 line and labelled rows separated by ideographic spaces.

        The buttons must cover all rows exactly once and include 复核.
        Unsupported or ambiguous layouts return None."""
        parts = text.strip().splitlines()
        labels = tuple(labels)
        if (
            len(parts) < 4
            or not parts[1].startswith("当前　")
            or len(set(labels)) != len(labels)
            or "复核" not in labels
        ):
            return None
        rows = parts[2:]
        if set(rows) != set(labels) - ACTIONS or len(set(rows)) != len(rows):
            return None
        joined = parts[1].split("　", 1)[1]
        filled = () if joined == "无" else tuple(joined.split(" → "))
        cols = [r.split("　") for r in rows]
        if len({len(x) for x in cols}) != 1 or len(cols[0]) < 2:
            return None
        keys = tuple(row[0] for row in cols)
        if (
            len(set(keys)) != len(keys)
            or not set(filled) <= set(keys)
            or len(filled) != len(set(filled))
            or any(not k or k in ACTIONS for k in keys)
        ):
            return None
        toggles = all(c[-1] in ("开", "关") for c in cols)
        if toggles:
            if tuple(c[0] for c in cols if c[-1] == "开") != filled:
                return None
            # A displayed toggle describes the draft. Never use it as a predictor.
            cols = [c[:-1] for c in cols]
        numbered = all(FIELD.fullmatch(k) for k in keys)
        if not numbered:
            cols = [r[1:] for r in cols]
        signature = []
        fields = []
        for col in zip(*cols, strict=True):
            matches = [FIELD.fullmatch(v) for v in col]
            if all(matches):
                units = {(m[1], m[3]) for m in matches}
                if len(units) != 1:
                    return None
                signature.append(["number", *next(iter(units))])
                fields.append(tuple(int(m[2]) for m in matches))
            elif not any(matches) and all(v and not N.search(v) for v in col):
                signature.append(["category"])
                fields.append(tuple(col))
            else:
                return None
        if not fields:
            return None
        shape = canonical([parts[0], signature, toggles, numbered])
        return cls(parts[0], shape, keys, filled, tuple(fields), toggles, numbered)

    def context_key(self, goal):
        """Only abstract the value slot. An unseen operator is not guessed."""
        return canonical([self.shape, N.sub("{n}", goal)])

    def evidence_key(self, goal):
        return hashlib.sha256(
            canonical([self.shape, goal, self.keys, self.cells]).encode()
        ).hexdigest()

    def candidates(self, goal):
        """The same small grammar is used for every app, regardless of its name."""
        if not self.toggles:
            for j, c in enumerate(self.cells):
                if type(c[0]) is int and len(set(c)) == len(c):
                    for rev in (False, True):
                        yield ("order", j, rev)
        for j, c in enumerate(self.cells):
            if type(c[0]) is not str:
                continue
            for value in sorted(set(c)):
                yield ("match", j, value)
                if self.label_column and len(N.findall(goal)) == 1:
                    for rev in (False, True):
                        for contiguous in (False, True):
                            yield ("take", j, value, rev, contiguous)
        for (i, c), (j, d) in combinations(enumerate(self.cells), 2):
            if type(c[0]) is not str or type(d[0]) is not str:
                continue
            for a in sorted(set(c)):
                for b in sorted(set(d)):
                    for op in ("both", "either"):
                        yield (op, i, a, j, b)

    def evaluate(self, program, goal):
        name, *args = program
        if name == "order":
            j, rev = args
            vals = self.cells[j]
            if len(set(vals)) != len(vals) or type(vals[0]) is not int:
                return None
            return tuple(
                self.keys[i] for i in sorted(range(len(vals)), key=vals.__getitem__, reverse=rev)
            )
        if name == "match":
            j, v = args
            return tuple(k for k, x in zip(self.keys, self.cells[j], strict=True) if x == v)
        if name in ("both", "either"):
            i, a, j, b = args
            op = all if name == "both" else any
            return tuple(
                k
                for k, x, y in zip(self.keys, self.cells[i], self.cells[j], strict=True)
                if op((x == a, y == b))
            )
        if name == "take":
            j, v, rev, contiguous = args
            numbers = N.findall(goal)
            if not self.label_column or len(numbers) != 1:
                return None
            n = int(numbers[0])
            if not 1 <= n <= len(self.keys):
                return None
            values = self.cells[0]
            if len(set(values)) != len(values):
                return None
            seq = sorted((values[i], k) for i, k in enumerate(self.keys) if self.cells[j][i] == v)
            positions = range(len(seq) - n + 1)
            for i in reversed(positions) if rev else positions:
                if not contiguous or seq[i + n - 1][0] - seq[i][0] == n - 1:
                    return tuple(k for _, k in seq[i : i + n])
        return None


Programs = tuple[tuple, ...]
Library = Mapping[str, Programs]


class Proposal(NamedTuple):
    draft: tuple[str, ...]
    programs: Programs
    imbalance: int
    prior_probes: int


class Learner:
    """Maintain a separate hypothesis pool per table schema and goal template."""

    def __init__(self, seed: Library | None = None, *, passive: bool = False):
        self._seed = dict(seed or {})
        self._passive = passive
        self._history = defaultdict(list)
        self._proposed = Counter()

    def observe(self, grid: Grid, goal: str, passed: bool) -> None:
        """Record the visible draft at review. Passive learning uses only successes."""
        if type(passed) is not bool:
            raise TypeError("Expected binary feedback")
        if passed or not self._passive:
            self._history[grid.context_key(goal)].append((grid, goal, passed))

    def survivors(self, context: str) -> Programs:
        """A program must reproduce every successful draft and avoid every failed one."""
        rows = self._history.get(context, ())
        programs = {p for g, goal, _ in rows for p in g.candidates(goal)}
        return tuple(
            sorted(
                p
                for p in programs
                if all((g.evaluate(p, goal) == g.filled) == ok for g, goal, ok in rows)
            )
        )

    def alternatives(self, grid: Grid, goal: str, *, limit: int = 4) -> list[Proposal]:
        """Allocate a batch of probes after observing a failure.

        Each distinct draft is one binary question. Prefer the split closest to
        half the pool, then less-probed programs, then a deterministic tie break.
        Only the caller can execute the proposed drafts and report the outcomes.
        """
        context = grid.context_key(goal)
        if self._passive or limit <= 0 or (grid, goal, False) not in self._history.get(context, ()):
            return []
        pool = self.survivors(context)
        groups = defaultdict(list)
        for p in pool:
            draft = grid.evaluate(p, goal)
            if draft and draft != grid.filled:
                groups[draft].append(p)

        def priority(group: Proposal):
            tag = hashlib.sha256(canonical([context, group.programs]).encode()).hexdigest()[:16]
            return group.imbalance, group.prior_probes, tag

        proposals = [
            Proposal(
                draft,
                tuple(ps),
                abs(len(pool) - 2 * len(ps)),
                sum(self._proposed[context, p] for p in ps),
            )
            for draft, ps in groups.items()
        ]
        chosen = sorted(proposals, key=priority)[:limit]
        for proposal in chosen:
            self._proposed.update((context, p) for p in proposal.programs)
        return chosen

    def publish(self) -> dict[str, Programs]:
        """Recheck all evidence. Two distinct positive pages are required per new rule.

        A later contradiction withdraws a learned rule or restores the fixed seed.
        Multiple drafts on the same page do not count as independent successes.
        """
        library = dict(self._seed)
        for context, rows in self._history.items():
            successes = {g.evidence_key(goal) for g, goal, ok in rows if ok}
            if len(successes) >= 2 and (pool := self.survivors(context)):
                library[context] = pool
        return library


def recommend(library: Library, grid: Grid, goal: str) -> tuple[str, ...] | None:
    """Require all surviving programs to agree on one nonempty visible draft."""
    programs = library.get(grid.context_key(goal), ())
    drafts = {grid.evaluate(p, goal) for p in programs}
    if len(drafts) != 1:
        return None
    draft = drafts.pop()
    if not draft or len(set(draft)) != len(draft) or not set(draft) <= set(grid.keys):
        return None
    return draft
