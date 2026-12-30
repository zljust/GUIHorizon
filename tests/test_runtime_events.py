"""Cross-check the runtime, CLI, optional observer and offline trace reader."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from guihorizon import GUIHorizon, RunMetrics, TaskState
from guihorizon.cli import main
from guihorizon.sandbox import run_demo


class RuntimeEventsTests(unittest.TestCase):
    def setUp(self):
        self.device = Mock(serial="test")
        self.device.screenshot.return_value = Image.new("RGB", (40, 60))
        self.policy = Mock()
        self.policy.predict_raw.return_value = '{"action":"TYPE","text":"never-log-this"}'
        self.agent = GUIHorizon(self.policy)

    def test_observation_is_optional_and_never_grants_consent(self):
        def broken(event):
            raise RuntimeError("private error")

        with self.assertLogs("guihorizon", "WARNING") as captured:
            result = self.agent.run(
                "sensitive",
                device=self.device,
                dry_run=False,
                confirm=lambda *_: False,
                on_event=broken,
            )
        self.assertEqual(result.reason, "declined")
        self.assertNotIn("private error", str(captured.output))
        self.device.execute.assert_not_called()

    def test_failure_is_reported_without_repeating_a_write(self):
        events = []
        task = TaskState("sensitive")
        self.device.execute.side_effect = OSError("never-log-this")
        with self.assertRaises(OSError):
            self.agent.run(
                task,
                device=self.device,
                dry_run=False,
                confirm=lambda *_: True,
                on_event=events.append,
            )
        self.assertTrue(task.uncertain)
        self.device.execute.assert_called_once()
        self.assertEqual(
            [(e.phase, e.outcome) for e in events[-2:]],
            [("execution", "error"), ("termination", "error")],
        )
        self.assertNotIn("never-log-this", repr(events))
        self.assertNotIn("sensitive", repr(events))

    def test_dispatched_but_unobserved_action_is_counted_once(self):
        frame = Image.new("RGB", (40, 60))
        self.device.screenshot.side_effect = [frame, frame, OSError(), OSError()]
        events = []
        task = TaskState("test")
        with self.assertRaises(OSError):
            self.agent.run(
                task,
                device=self.device,
                dry_run=False,
                confirm=lambda *_: True,
                settle_seconds=0,
                on_event=events.append,
            )
        self.assertTrue(task.uncertain)
        self.assertEqual(task.executed, 1)
        self.device.execute.assert_called_once()
        metrics = RunMetrics()
        for event in events:
            metrics(event)
        self.assertEqual(metrics.summary()["executions"]["model"], 1)
        self.assertEqual(
            [(e.phase, e.outcome) for e in events[-2:]],
            [("execution", "unobserved"), ("termination", "error")],
        )

    def test_invalid_output_then_preview(self):
        self.policy.predict_raw.side_effect = ["invalid", '{"action":"KEY_BACK"}']
        metrics = RunMetrics()
        with self.assertLogs("guihorizon", "WARNING"):
            result = self.agent.run("sample", device=self.device, on_event=metrics)
        self.assertEqual(result.reason, "preview")
        summary = metrics.summary()
        self.assertEqual(summary["replans"], 1)
        self.assertEqual(summary["predictions"]["model"], 2)
        self.assertEqual(summary["stop_reasons"], {"preview": 1})
        self.device.execute.assert_not_called()

    def test_first_observation_can_complete_without_a_prediction(self):
        events = []
        result = self.agent.run(
            "sample", device=self.device, goal=lambda _: True, on_event=events.append
        )
        self.assertEqual(result.reason, "verified")
        self.assertEqual([(e.step, e.outcome) for e in events], [(0, "verified")])
        self.policy.predict_raw.assert_not_called()

    def test_same_goal_across_changed_layout_and_failed_skill(self):
        for name, expected in (
            ("normal", (3, 0, 0)),
            ("stale", (3, 1, 0)),
            ("failed-skill", (4, 0, 1)),
        ):
            with self.subTest(name=name):
                metrics = RunMetrics()
                result = run_demo(name, on_event=metrics).result
                summary = metrics.summary()
                self.assertEqual(result.reason, "verified")
                self.assertEqual(
                    (sum(summary["executions"].values()), summary["replans"], summary["fallbacks"]),
                    expected,
                )

    def command(self, *args):
        out = io.StringIO()
        with (
            redirect_stdout(out),
            patch("guihorizon.cli.AndroidDevice") as android,
            patch("guihorizon.cli.load_predictor") as load,
        ):
            self.assertEqual(main(list(args)), 0)
            android.assert_not_called()
            load.assert_not_called()
        return json.loads(out.getvalue())

    def test_demo_report_and_inspection_do_not_require_adb_or_weights(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b, report = (str(Path(tmp) / f) for f in ("a.jsonl", "b.jsonl", "demo.html"))
            self.command("demo", "--trace", a)
            result = self.command("demo", "--scenario", "stale", "--trace", b, "--report", report)
            self.assertEqual(result["metrics"]["replans"], 1)
            self.assertIn("data:image/png", Path(report).read_text(encoding="utf-8"))
            self.assertEqual(self.command("inspect", b)["unlogged_rounds"], 1)
            delta = self.command("inspect", a, "--compare", b)
            self.assertEqual(delta["first_difference"]["fields"], ["step"])
            for args in (
                ["--report", report],
                ["--trace", a],
                ["--trace", tmp + "/c", "--report", tmp + "/c"],
            ):
                with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as err:
                    main(["demo", *args])
                self.assertEqual(err.exception.code, 2)
            self.assertFalse((Path(tmp) / "c").exists())
