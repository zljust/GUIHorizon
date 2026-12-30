"""Drive the paired request protocol through a real loopback server and a fake device."""

import io
import json
import unittest
from contextlib import redirect_stderr
from http.client import HTTPConnection
from unittest.mock import Mock, patch

from PIL import Image

from guihorizon import GUIHorizon
from guihorizon.cli import _approve, main
from guihorizon_server.host import process_next
from guihorizon_server.service import DEMO_TASK, TaskInbox, serve


class HostTests(unittest.TestCase):
    def exchange(self, mode, task, terminal, reviewer, agent=None, device=None, limit=8):
        inbox = TaskInbox(mode)
        with serve(inbox, port=0) as server:

            def api(method, path, data=None):
                client = HTTPConnection(*server.server_address, timeout=4)
                try:
                    headers = {
                        "Authorization": f"Bearer {inbox.code}",
                        "Content-Type": "application/json",
                    }
                    client.request(method, path, body=data, headers=headers)
                    response = client.getresponse()
                    self.assertEqual(response.status, 202 if method == "POST" else 200)
                    return json.loads(response.read())
                finally:
                    client.close()

            start = api("POST", "/v1/tasks", json.dumps({"task": task}))
            self.assertEqual(start["status"], "pending")
            with patch("sys.stdin", io.StringIO(terminal)), redirect_stderr(io.StringIO()):
                self.assertTrue(
                    process_next(
                        inbox, agent=agent, device=device, review=reviewer, max_steps=limit
                    )
                )
            final = api("GET", "/v1/tasks/" + start["id"])
            self.assertNotIn(task, json.dumps(final, ensure_ascii=False))
            return final

    def test_demo_uses_its_own_state_verifier(self):
        review = Mock()
        with patch("guihorizon_server.host.AndroidDevice") as adb:
            status = self.exchange("demo", DEMO_TASK, "", review)
        self.assertEqual(
            (status["status"], status["steps"], status["reason"]), ("completed", 3, "verified")
        )
        review.assert_not_called()
        adb.assert_not_called()

    def test_demo_budget_stops_short_of_goal(self):
        result = self.exchange("demo", DEMO_TASK, "", Mock(), limit=2)
        self.assertEqual(
            (result["status"], result["reason"], result["steps"]), ("failed", "step_limit", 2)
        )

    def test_task_and_action_are_separate_approvals(self):
        for text, allow, expected in (
            ("no\n", True, 0),
            ("START\n", False, 0),
            ("START\n", True, 1),
        ):
            with self.subTest(text=text, allow=allow):
                policy = Mock()
                policy.predict_raw.side_effect = ['{"action":"KEY_BACK"}', '{"action":"STOP"}']
                device = Mock(serial="synthetic")
                device.screenshot.return_value = Image.new("RGB", (18, 32))
                review = Mock(return_value=allow)
                status = self.exchange(
                    "device", "Go back one page", text, review, GUIHorizon(policy), device
                )
                self.assertEqual(device.execute.call_count, expected)
                self.assertEqual(status["steps"], expected)
                self.assertEqual(review.call_count, int(text.startswith("START")))
                self.assertEqual(status["reason"], "model_stop" if expected else "declined")
                if not text.startswith("START"):
                    device.screenshot.assert_not_called()
                    policy.predict_raw.assert_not_called()

    def test_terminal_feedback_during_paired_task(self):
        policy = Mock()
        policy.predict_raw.side_effect = ['{"action":"KEY_BACK"}'] * 3 + ['{"action":"STOP"}']
        device = Mock(serial="synthetic")
        device.screenshot.return_value = Image.new("RGB", (18, 32))
        status = self.exchange(
            "device",
            "Plan trip",
            "START\nADD Less walking\nREPLACE Show map\nEXECUTE\n",
            _approve,
            GUIHorizon(policy),
            device,
        )
        self.assertEqual(
            [c.args[1] for c in policy.predict_raw.call_args_list],
            ["Plan trip", "Plan trip\n补充要求：Less walking", "Show map", "Show map"],
        )
        self.assertEqual((status["steps"], status["reason"]), (1, "model_stop"))
        self.assertNotIn("Show map", json.dumps(status))
        self.assertEqual(device.execute.call_count, 1)

    def test_incomplete_feedback_declines_action(self):
        for text in ("ADD ", "REPLACE", "EXECUTE later", ""):
            with self.subTest(text=text):
                policy, device = Mock(), Mock(serial="synthetic")
                policy.predict_raw.return_value = '{"action":"KEY_BACK"}'
                device.screenshot.return_value = Image.new("RGB", (18, 32))
                status = self.exchange(
                    "device", "Go back", f"START\n{text}\n", _approve, GUIHorizon(policy), device
                )
                self.assertEqual((status["steps"], status["reason"]), (0, "declined"))
                device.execute.assert_not_called()

    def test_successful_dispatch_is_counted_when_both_followup_captures_fail(self):
        policy = Mock()
        policy.predict_raw.return_value = '{"action":"KEY_BACK"}'
        device = Mock(serial="synthetic")
        screen = Image.new("RGB", (18, 32))
        device.screenshot.side_effect = [screen, screen, OSError(), OSError()]
        with patch("guihorizon.agent.time.sleep"):
            status = self.exchange(
                "device", "Back", "START\n", Mock(return_value=True), GUIHorizon(policy), device
            )
        self.assertEqual(status["status"], "failed")
        self.assertEqual(status["steps"], 1)
        self.assertNotEqual(status["reason"], "verified")
        device.execute.assert_called_once()
        self.assertEqual(device.screenshot.call_count, 4)

    def test_unknown_dispatch_never_retries_or_echoes_an_exception(self):
        policy = Mock()
        policy.predict_raw.return_value = '{"action":"KEY_BACK"}'
        device = Mock(serial="synthetic")
        device.screenshot.return_value = Image.new("RGB", (18, 32))
        device.execute.side_effect = OSError("private details")
        status = self.exchange(
            "device",
            "Inspect display",
            "START\n",
            Mock(return_value=True),
            GUIHorizon(policy),
            device,
        )
        self.assertEqual(status["status"], "failed")
        self.assertEqual(status["reason"], "internal_error")
        self.assertNotIn("private details", str(status))
        device.execute.assert_called_once()

    def test_device_startup_requires_model_serial_and_tty(self):
        for args in (
            [],
            ["--device", "sample"],
            ["--device", "sample", "--model", "missing"],
            ["--demo", "--model", "missing"],
            ["--demo", "--port", "0"],
            ["--demo", "--max-steps", "0"],
        ):
            with (
                self.subTest(args=args),
                redirect_stderr(io.StringIO()),
                patch("sys.stdin", io.StringIO()),
                patch("guihorizon_server.host.AndroidDevice") as adb,
                self.assertRaises(SystemExit) as error,
            ):
                main(["serve", *args])
            self.assertEqual(error.exception.code, 2)
            adb.assert_not_called()
