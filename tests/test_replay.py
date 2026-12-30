"""Trace diagnostics use only execution metadata, never a device or a model."""

import json
import tempfile
import unittest
from pathlib import Path

from guihorizon.replay import compare_traces, inspect_trace


def event(step, **changes):
    row = dict(
        step=step, version=1, source="model", kind="tap", screen_changed=True, skill_verified=None
    )
    return {**row, **changes}


class ReplayTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.left = Path(temp.name) / "a.jsonl"
        self.right = Path(temp.name) / "b.jsonl"

    def write(self, path, *records):
        path.write_text("\n".join(map(json.dumps, records)), encoding="utf-8")

    def test_gaps_unverified_skill_and_next_execution(self):
        self.write(
            self.left,
            event(3, source="skill", kind="launch", skill_verified=True),
            event(4, source="skill", skill_verified=False, screen_changed=False),
            event(7, kind="wait", version=2, screen_changed=False),
            event(8, kind="tap", version=2),
            event(9, kind="type", version=2, screen_changed=False),
        )
        original = self.left.read_bytes()
        report = inspect_trace(str(self.left))
        self.assertEqual(self.left.read_bytes(), original)
        self.assertEqual(report["executed"], 5)
        self.assertEqual(report["by_source"], {"model": 3, "skill": 2})
        self.assertEqual(report["by_kind"], {"launch": 1, "tap": 2, "wait": 1, "type": 1})
        self.assertEqual((report["planning_gaps"], report["unlogged_rounds"]), (2, 4))
        self.assertEqual((report["unchanged"], report["longest_unchanged_run"]), (3, 2))
        self.assertEqual(report["skill_failures"], 1)
        self.assertEqual(report["after_skill_failure"], {"model": 1, "skill": 0, "unobserved": 0})
        self.assertEqual(json.loads(json.dumps(report)), report)

    def test_missing_followup_is_distinct_from_another_skill(self):
        self.write(
            self.left,
            event(1, source="skill", skill_verified=False),
            event(2, source="skill", skill_verified=False),
        )
        report = inspect_trace(self.left)
        self.assertEqual(report["skill_failures"], 2)
        self.assertEqual(report["after_skill_failure"], {"model": 0, "skill": 1, "unobserved": 1})

    def test_empty_and_equivalent_encodings(self):
        for rows in ([], [event(2), event(5, kind="back")]):
            self.write(self.left, *rows)
            self.right.write_bytes(
                b"".join(json.dumps(r, sort_keys=True).encode() + b"\r\n" for r in rows)
            )
            self.assertEqual(inspect_trace(self.left)["executed"], len(rows))
            result = compare_traces(self.left, self.right)
            self.assertTrue(result["equal"])
            self.assertIsNone(result["first_difference"])

    def test_first_divergence_is_by_execution_index(self):
        self.write(self.left, event(2), event(4, kind="home"), event(7))
        self.write(self.right, event(2), event(5, screen_changed=False))
        result = compare_traces(self.left, self.right)
        self.assertFalse(result["equal"])
        self.assertEqual((result["left_count"], result["right_count"]), (3, 2))
        difference = result["first_difference"]
        self.assertEqual(difference["index"], 2)
        self.assertEqual(difference["fields"], ["step", "kind", "screen_changed"])
        self.assertEqual(difference["left"], event(4, kind="home"))
        self.assertEqual(difference["right"], event(5, screen_changed=False))
        self.assertEqual(json.loads(json.dumps(result)), result)

    def test_shorter_trace_in_either_position(self):
        self.write(self.left, event(1))
        self.write(self.right, event(1), event(4))
        for a, b, missing in ((self.left, self.right, "left"), (self.right, self.left, "right")):
            diff = compare_traces(a, b)["first_difference"]
            self.assertEqual((diff["index"], diff["fields"]), (2, ["length"]))
            self.assertIsNone(diff[missing])

    def test_corrupt_tail_after_difference_is_not_ignored(self):
        self.write(self.left, event(1))
        self.write(self.right, event(1, kind="swipe"), event(2), event(2))
        with self.assertRaisesRegex(ValueError, "right trace line 3"):
            compare_traces(self.left, self.right)

    def test_reject_invalid_schema_without_echoing_values(self):
        bad = [
            [],
            {},
            event(2, unexpected="secret"),
            event(2, kind="secret"),
            event(2, kind="stop"),
            event(2, source=[]),
            event(2, kind={}),
            event(2, source="secret"),
            event(2, screen_changed=1),
            event(2, skill_verified=False),
            event(2, source="skill"),
            event(2, source="skill", skill_verified=1),
            event(True),
            event(2.0),
            event(0),
            event(2, version=True),
            event(2, version=0),
            event(1, version=2),
        ]
        for row in bad:
            self.write(self.left, event(1), row)
            with self.assertRaisesRegex(ValueError, "line 2") as error:
                inspect_trace(self.left)
            self.assertNotIn("secret", str(error.exception))

    def test_version_cannot_go_backwards(self):
        self.write(self.left, event(1, version=2), event(3))
        with self.assertRaisesRegex(ValueError, "line 2.*version"):
            inspect_trace(self.left)

    def test_bad_lines_are_bounded_and_redacted(self):
        record = json.dumps(event(1)).encode()
        for raw in (
            b"\n",
            b"secret\xff",
            b"secret{",
            b"[" * 2000,
            record + b" " * 4096,
            b'{"step":1,' + record[1:],
        ):
            self.left.write_bytes(raw)
            with self.assertRaisesRegex(ValueError, "line 1") as error:
                inspect_trace(self.left)
            self.assertNotIn("secret", str(error.exception))
