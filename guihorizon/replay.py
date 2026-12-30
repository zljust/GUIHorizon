"""Inspect recorded control metadata offline. No actions are dispatched or goals inferred."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterator
from itertools import zip_longest
from pathlib import Path
from typing import Any, BinaryIO

_FIELDS = ("step", "version", "source", "kind", "screen_changed", "skill_verified")
_KINDS = ("tap", "long_press", "swipe", "type", "back", "home", "wait", "launch")
_MAX_LINE = 4096  # Bytes, including an optional line ending.
_Event = dict[str, Any]


def _unique(pairs: list[tuple[str, Any]]) -> _Event:
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError("Duplicate field.")
    return record


def _events(stream: BinaryIO, label: str = "trace") -> Iterator[_Event]:
    line = last_step = last_version = 0
    while raw := stream.readline(_MAX_LINE + 1):
        line += 1
        prefix = f"{label} line {line}"
        if len(raw) > _MAX_LINE:
            raise ValueError(f"{prefix}: record exceeds {_MAX_LINE} bytes.")
        try:
            item = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
        except (ValueError, RecursionError):
            # Decoder errors can quote the original input. Do not expose it to CLI logs.
            raise ValueError(f"{prefix}: invalid JSON or duplicate field.") from None
        if not isinstance(item, dict) or item.keys() != set(_FIELDS):
            raise ValueError(f"{prefix}: expected exactly six control fields.")
        step, version = item["step"], item["version"]
        if type(step) is not int or step <= last_step:
            raise ValueError(f"{prefix}: expected a positive, strictly increasing step.")
        if type(version) is not int or version < 1 or version < last_version:
            raise ValueError(f"{prefix}: expected a positive, nondecreasing version.")
        source, verdict = item["source"], item["skill_verified"]
        if source not in ("model", "skill") or item["kind"] not in _KINDS:
            raise ValueError(f"{prefix}: unknown source or executed action kind.")
        if type(item["screen_changed"]) is not bool:
            raise ValueError(f"{prefix}: screen_changed must be boolean.")
        if (source == "model" and verdict is not None) or (
            source == "skill" and type(verdict) is not bool
        ):
            raise ValueError(f"{prefix}: skill_verified does not match source.")
        last_step, last_version = step, version
        yield item


def inspect_trace(path: str | Path) -> _Event:
    """Summarize recorded inputs, including waits, in constant space.

    Planning gaps include skipped rounds before the first execution. A gap cannot
    identify its cause. A failed skill at EOF has no observed next execution.
    """
    kinds: Counter[str] = Counter()
    sources = {"model": 0, "skill": 0}
    following = {"model": 0, "skill": 0, "unobserved": 0}
    previous = gaps = unchanged = streak = longest = 0
    failed = False
    with Path(path).open("rb") as stream:
        for event in _events(stream):
            source = event["source"]
            kinds[event["kind"]] += 1
            sources[source] += 1
            if failed:
                following[source] += 1
            failed = event["skill_verified"] is False
            gaps += event["step"] > previous + 1
            previous = event["step"]
            streak = 0 if event["screen_changed"] else streak + 1
            unchanged += streak > 0
            longest = max(longest, streak)
    following["unobserved"] = int(failed)
    executed = sum(sources.values())
    return {
        "executed": executed,
        "by_kind": dict(kinds),
        "by_source": sources,
        "planning_gaps": gaps,
        "unlogged_rounds": previous - executed,
        "unchanged": unchanged,
        "longest_unchanged_run": longest,
        "skill_failures": sum(following.values()),
        "after_skill_failure": following,
    }


def compare_traces(left: str | Path, right: str | Path) -> _Event:
    """Align by execution order and compare all six fields, even when step IDs skip.

    Indices start at one. Both tails are validated even after the first difference.
    Matching metadata cannot establish identical inputs, screens or task outcomes.
    """
    difference = None
    left_count = right_count = 0
    with Path(left).open("rb") as a, Path(right).open("rb") as b:
        pairs = zip_longest(_events(a, "left trace"), _events(b, "right trace"))
        for index, (one, two) in enumerate(pairs, 1):
            left_count += one is not None
            right_count += two is not None
            if difference is None and one != two:
                fields = (
                    ["length"]
                    if one is None or two is None
                    else [key for key in _FIELDS if one[key] != two[key]]
                )
                difference = {"index": index, "fields": fields, "left": one, "right": two}
    return {
        "equal": difference is None,
        "left_count": left_count,
        "right_count": right_count,
        "first_difference": difference,
    }
