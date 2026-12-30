"""Event privacy, phase validation and aggregate accounting."""

import json
import sys
import unittest
from dataclasses import FrozenInstanceError, asdict, replace

from guihorizon import Action
from guihorizon.telemetry import RunEvent, RunMetrics


class EventTests(unittest.TestCase):
    def test_metadata_only(self):
        action = Action("type", text="private input")
        event = RunEvent("prediction", 1, 1, "model", action.kind, "proposed", 1.25)
        self.assertEqual(
            asdict(event),
            dict(
                phase="prediction",
                step=1,
                version=1,
                source="model",
                kind="type",
                outcome="proposed",
                elapsed_ms=1.25,
            ),
        )
        self.assertNotIn(action.text, json.dumps(asdict(event)))
        self.assertFalse(hasattr(event, "__dict__"))
        with self.assertRaises(FrozenInstanceError):
            event.kind = "tap"
        for field in ("task", "text", "x", "y", "screen", "history", "serial", "error"):
            with self.subTest(field=field), self.assertRaises(TypeError):
                replace(event, **{field: action.text})

    def test_reject_labels_without_echoing_payloads(self):
        class CustomString(str):
            pass

        event = RunEvent("prediction", 1, 1)
        for field in ("phase", "source", "kind", "outcome"):
            for value in ("private input", ["private input"], {}, 1, True):
                with self.subTest(field=field), self.assertRaises(ValueError) as caught:
                    replace(event, **{field: value})
                self.assertNotIn("private input", str(caught.exception))
        with self.assertRaises(ValueError):
            replace(event, source=CustomString("model"))
        for phase, outcome in (
            ("prediction", "approved"),
            ("approval", "proposed"),
            ("execution", "declined"),
            ("termination", "skill_failed"),
        ):
            with self.subTest(phase=phase), self.assertRaises(ValueError):
                replace(event, phase=phase, outcome=outcome)

    def test_validate_numbers_and_allow_immediate_termination(self):
        early = RunEvent("termination", 0, 1, outcome="interrupted")
        for phase in ("prediction", "approval", "execution"):
            with self.subTest(phase=phase), self.assertRaises(ValueError):
                RunEvent(phase, 0, 1)
        for field in ("version", "step", "elapsed_ms"):
            for value in (-1, True, "1", None, float("nan"), float("inf")):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    replace(early, **{field: value})
        for changes in ({"version": 0}, {"step": 1.1}, {"elapsed_ms": 10**500}):
            with self.assertRaises(ValueError):
                replace(early, **changes)


class MetricsTests(unittest.TestCase):
    def test_skill_failure_stale_approval_and_success(self):
        metrics = RunMetrics()
        for event in (
            RunEvent("prediction", 1, 1, "skill", "tap", "proposed", 0.8),
            RunEvent("approval", 1, 1, "skill", "tap", "approved", 400),
            RunEvent("execution", 1, 1, "skill", "tap", "skill_failed", 80),
            RunEvent("prediction", 2, 1, "model", "type", "proposed", 60),
            RunEvent("approval", 2, 1, "model", "type", "stale", 100),
            RunEvent("prediction", 3, 2, "model", "back", "proposed", 64),
            RunEvent("approval", 3, 2, "model", "back", "approved"),
            RunEvent("execution", 3, 2, "model", "back", "executed", 40),
            RunEvent("termination", 3, 2, outcome="verified"),
        ):
            metrics(event)
        self.assertEqual(
            json.loads(json.dumps(metrics.summary(), allow_nan=False)),
            {
                "predictions": {"model": 2, "skill": 1},
                "executions": {"model": 1, "skill": 1},
                "policy_ms": {"model": 124.0, "skill": 0.8},
                "replans": 1,
                "fallbacks": 1,
                "stop_reasons": {"verified": 1},
            },
        )

    def test_retry_requires_another_prediction_in_the_same_run(self):
        metrics = RunMetrics()
        for step in (1, 2):
            metrics(RunEvent("prediction", step, 1, "model", outcome="invalid_action"))
        metrics(RunEvent("termination", 2, 1, outcome="invalid_action"))
        metrics(RunEvent("prediction", 1, 1, "model", "tap", "fallback"))
        metrics(RunEvent("execution", 1, 1, "model", "tap", "error"))
        metrics(RunEvent("termination", 1, 1, outcome="error"))
        metrics(RunEvent("termination", 0, 1, outcome="interrupted"))
        result = metrics.summary()
        self.assertEqual(result["predictions"], {"model": 3, "skill": 0})
        self.assertEqual(result["executions"], {"model": 0, "skill": 0})
        self.assertEqual(result["replans"], 1)
        self.assertEqual(result["fallbacks"], 1)
        self.assertEqual(
            result["stop_reasons"], {"invalid_action": 1, "error": 1, "interrupted": 1}
        )

    def test_detached_snapshots_missing_labels_and_invalid_input(self):
        metrics = RunMetrics()
        metrics(RunEvent("prediction", 1, 1, elapsed_ms=sys.float_info.max))
        metrics(RunEvent("execution", 1, 1, "skill", "launch", "skill_verified"))
        metrics(RunEvent("termination", 1, 1))
        result = metrics.summary()
        self.assertEqual(result["predictions"]["unspecified"], 1)
        self.assertEqual(result["executions"]["skill"], 1)
        self.assertEqual(result["stop_reasons"], {"unspecified": 1})
        with self.assertRaises(TypeError):
            metrics({"phase": "prediction", "task": "private input"})
        with self.assertRaises(ValueError):
            metrics(RunEvent("prediction", 2, 1, elapsed_ms=sys.float_info.max))
        self.assertEqual(metrics.summary(), result)
        for value in result.values():
            if isinstance(value, dict):
                value.clear()
        self.assertEqual(metrics.summary()["policy_ms"]["unspecified"], sys.float_info.max)
        self.assertNotIn("private input", json.dumps(metrics.summary(), allow_nan=False))


if __name__ == "__main__":
    unittest.main()
