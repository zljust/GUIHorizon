"""Exercise control flow with scripted model responses and in-memory displays."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from guihorizon import Action, GUIHorizon, Skill, TaskState, TaskUpdate
from guihorizon.android import AndroidDevice, AndroidError

TAP = '{"action":"CLICK","touch_coord":[250,500]}'
BACK = '{"action":"KEY_BACK"}'
STOP = '{"action":"STOP"}'


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.screen = Image.new("RGB", (16, 32), "white")
        self.changed = Image.new("RGB", self.screen.size, "gray")
        self.device = Mock(spec=["serial", "screenshot", "execute"])
        self.device.serial = "primary"
        self.device.screenshot.return_value = self.screen
        self.predictor = Mock(spec=["predict_raw"])
        self.predictor.predict_raw.return_value = TAP
        self.agent = GUIHorizon(self.predictor)
        self.confirm = Mock(return_value=True)

    def live(self, task="test", **kwargs):
        return self.agent.run(
            task,
            device=self.device,
            dry_run=False,
            confirm=self.confirm,
            settle_seconds=0,
            **kwargs,
        )

    def test_preview_and_explicit_consent(self):
        preview = self.agent.run("test", device=self.device, confirm=self.confirm)
        self.assertEqual((preview.reason, preview.steps), ("preview", 0))
        self.assertEqual(preview.last_action, Action("tap", x=0.25, y=0.5))
        self.confirm.assert_not_called()
        with self.assertRaises(ValueError):
            self.agent.run("test", device=self.device, dry_run=False)
        for answer in (False, None, 1, "yes"):
            self.confirm.return_value = answer
            self.assertEqual(self.live().reason, "declined")
        self.device.execute.assert_not_called()

    def test_changed_screen_discards_approval(self):
        self.device.screenshot.side_effect = [self.screen, self.changed]
        result = self.live(max_steps=1)
        self.assertEqual((result.reason, result.steps), ("stale", 0))
        self.confirm.assert_called_once()
        self.device.execute.assert_not_called()

    def test_revised_goal_requires_new_prediction_and_confirmation(self):
        state = TaskState("initial", constraints=("stay in the app",))
        self.predictor.predict_raw.side_effect = [TAP, BACK]

        def review(action, observation):
            if observation.version == 1:
                state.revise("return to list")
            return True

        self.confirm.side_effect = review
        result = self.live(state, max_steps=2)
        self.assertEqual([call.args[1].version for call in self.confirm.call_args_list], [1, 2])
        self.assertEqual(self.predictor.predict_raw.call_args.args[1], state.instruction)
        self.assertEqual((result.reason, result.steps), ("step_limit", 1))
        self.device.execute.assert_called_once_with(Action("back"), expected_size=self.screen.size)

    def test_follow_up_retains_goal_and_history_and_replans(self):
        state = TaskState("Find a route", constraints=("Do not book",))
        self.predictor.predict_raw.side_effect = [TAP, BACK, BACK, STOP]
        self.confirm.side_effect = [True, TaskUpdate("Less walking"), True]
        result = self.live(state, max_steps=4)
        self.assertEqual((result.steps, result.reason), (2, "model_stop"))
        self.assertEqual([c.args[1].version for c in self.confirm.call_args_list], [1, 1, 2])
        latest = self.confirm.call_args_list[2].args[1]
        self.assertEqual(latest.history, (Action("tap", x=0.25, y=0.5),))
        self.assertEqual(
            latest.instruction, "Find a route\n补充要求：Less walking\n约束：Do not book"
        )
        self.assertEqual(self.predictor.predict_raw.call_args_list[2].args[1], latest.instruction)
        self.assertEqual(
            [c.args[0].kind for c in self.device.execute.call_args_list], ["tap", "back"]
        )

    def test_replacement_drops_obsolete_goal_and_does_not_auto_approve(self):
        state = TaskState("Find a route", constraints=("Do not book",))
        self.predictor.predict_raw.side_effect = [TAP, TAP, BACK]
        self.confirm.side_effect = [
            TaskUpdate("By bus"),
            TaskUpdate("Go back", replace_goal=True),
            False,
        ]
        result = self.live(state, max_steps=3)
        self.assertEqual((result.reason, result.steps), ("declined", 0))
        self.assertEqual(state.instruction, "Go back\n约束：Do not book")
        self.assertEqual(state.version, 3)
        self.device.execute.assert_not_called()

    def test_update_at_budget_limit_never_executes(self):
        self.confirm.return_value = TaskUpdate("Only free options")
        result = self.live("Find events", max_steps=1)
        self.assertEqual((result.reason, result.steps), ("stale", 0))
        self.assertEqual(result.state.task, "Find events\n补充要求：Only free options")
        self.device.execute.assert_not_called()

    def test_stop_and_verified_completion(self):
        self.predictor.predict_raw.return_value = STOP
        self.assertEqual(self.live().reason, "model_stop")
        self.assertEqual(self.live(goal=lambda view: False).reason, "unverified_stop")
        self.assertEqual(self.live(goal=lambda view: True).reason, "verified")
        self.assertEqual(self.predictor.predict_raw.call_count, 2)
        self.confirm.assert_not_called()
        self.device.execute.assert_not_called()

    def test_goal_after_last_step(self):
        self.device.screenshot.side_effect = [self.screen, self.screen, self.changed]
        result = self.live(max_steps=1, goal=lambda view: view.screen == self.changed)
        self.assertEqual((result.reason, result.steps), ("verified", 1))

    def test_repeated_input_stops_but_wait_obeys_step_limit(self):
        self.assertEqual(self.live().reason, "repeated_action")
        self.device.execute.assert_called_once()
        self.predictor.predict_raw.return_value = '{"action":"WAIT"}'
        result = self.live(max_steps=2)
        self.assertEqual((result.reason, result.steps), ("step_limit", 2))
        self.assertEqual(self.confirm.call_count, 3)

    def test_malformed_outputs_have_a_bounded_retry(self):
        self.predictor.predict_raw.side_effect = ["invalid", STOP, "invalid", "{}"]
        self.assertEqual(self.live().reason, "model_stop")
        self.assertEqual(self.live(max_steps=8).reason, "invalid_action")
        self.assertEqual(self.predictor.predict_raw.call_count, 4)
        self.device.execute.assert_not_called()

    def test_read_can_retry_once(self):
        self.device.screenshot.side_effect = [
            OSError(),
            self.screen,
            AndroidError(),
            AndroidError(),
        ]
        self.assertEqual(self.agent.run("test", device=self.device).reason, "preview")
        with self.assertRaises(AndroidError):
            self.live()
        self.assertEqual(self.device.screenshot.call_count, 4)
        self.device.execute.assert_not_called()

    def test_unsupported_adb_text_leaves_a_resumable_snapshot(self):
        state = TaskState("Search")
        self.predictor.predict_raw.return_value = '{"action":"TYPE","text":"天坛公园"}'
        with (
            patch.object(AndroidDevice, "devices", return_value=["primary"]),
            patch.object(AndroidDevice, "_capture", return_value=self.screen),
            patch.object(AndroidDevice, "_rotation", return_value=0),
            patch.object(AndroidDevice, "_adb") as send,
        ):
            self.device = AndroidDevice()
            with self.assertRaises(AndroidError):
                self.live(state)
            send.assert_not_called()
        self.assertFalse(state.uncertain)
        self.assertEqual((state.executed, state.history), (0, []))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            state.save(path)
            restored = TaskState.load(path)
            self.assertEqual(restored, state)

    def test_rotation_during_approval_invalidates_identical_pixels(self):
        with (
            patch.object(AndroidDevice, "devices", return_value=["primary"]),
            patch.object(AndroidDevice, "_capture", return_value=self.screen),
            patch.object(AndroidDevice, "_rotation", side_effect=[0, 2]),
            patch.object(AndroidDevice, "_adb") as send,
        ):
            self.device = AndroidDevice()
            result = self.live(max_steps=1)
            self.assertEqual((result.reason, result.steps), ("stale", 0))
            self.assertFalse(result.state.uncertain)
            send.assert_not_called()

    def test_final_screen_change_replans_and_requires_fresh_consent(self):
        self.predictor.predict_raw.side_effect = [TAP, BACK]
        frames = [self.screen, self.screen, self.changed] + [self.changed] * 4
        with (
            patch.object(AndroidDevice, "devices", return_value=["primary"]),
            patch.object(AndroidDevice, "_capture", side_effect=frames),
            patch.object(AndroidDevice, "_rotation", return_value=0),
            patch.object(AndroidDevice, "_adb", return_value=b"") as send,
        ):
            self.device = AndroidDevice()
            result = self.live(max_steps=2)
        self.assertEqual(result.steps, 1)
        self.assertFalse(result.state.uncertain)
        self.assertEqual(result.state.history, [Action("back")])
        self.assertEqual(self.confirm.call_count, 2)
        self.assertEqual(self.confirm.call_args.args[1].screen, self.changed)
        send.assert_called_once_with("shell", "input keyevent KEYCODE_BACK")

    def test_ambiguous_write_blocks_retry_and_resume(self):
        state = TaskState("test")
        self.device.execute.side_effect = AndroidError("unknown outcome")
        with self.assertRaises(AndroidError):
            self.live(state)
        self.assertTrue(state.uncertain)
        with self.assertRaises(ValueError):
            self.live(state)
        self.device.execute.assert_called_once()

    def test_lost_feedback_keeps_dispatched_action_uncertain(self):
        state = TaskState("test")
        self.device.screenshot.side_effect = [self.screen, self.screen, OSError(), OSError()]
        with self.assertRaises(OSError):
            self.live(state)
        self.assertTrue(state.uncertain)
        self.assertEqual(state.executed, 1)
        self.device.execute.assert_called_once()

    def test_resume_requires_original_display_and_device(self):
        first = self.live(max_steps=1)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            first.state.save(path)
            resumed = TaskState.load(path)
        for serial, frame in (("secondary", self.screen), ("primary", self.changed)):
            self.device.serial = serial
            self.device.screenshot.return_value = frame
            with self.assertRaises(ValueError):
                self.live(resumed)
        self.device.serial = "primary"
        self.device.screenshot.return_value = self.screen
        self.predictor.predict_raw.return_value = STOP
        result = self.live(resumed)
        self.assertEqual((result.steps, result.state.executed), (0, 1))
        self.assertEqual(self.predictor.predict_raw.call_args.args[2], [json.loads(TAP)])
        self.device.execute.assert_called_once()

    def test_skill_binding_confirmation_and_verification(self):
        propose = Mock(return_value=Action("tap", x=0.75, y=0.5))
        verify = Mock(return_value=True)
        skill = Skill("open", lambda view: {"name": view.instruction}, propose, verify)
        self.agent.skills.register(skill)
        with self.assertRaises(ValueError):
            self.agent.skills.register(skill)
        self.device.screenshot.side_effect = [self.screen, self.screen, self.changed]
        self.live("demo", max_steps=1)
        propose.assert_called_once_with({"name": "demo"})
        approved, before = self.confirm.call_args.args
        self.assertEqual(approved, propose.return_value)
        self.device.execute.assert_called_once_with(approved, expected_size=self.screen.size)
        original, after, bindings = verify.call_args.args
        self.assertEqual(
            (original, after.screen, bindings), (before, self.changed, {"name": "demo"})
        )
        self.assertEqual(after.history, (approved,))
        self.predictor.predict_raw.assert_not_called()

    def test_conflicting_or_faulty_skills_defer_to_model(self):
        propose = Mock(return_value=Action("home"))
        verify = Mock(return_value=True)
        one = Skill("a", lambda view: {}, propose, verify)
        two = Skill("b", lambda view: {}, propose, verify)
        broken = Skill("broken", Mock(side_effect=RuntimeError()), propose, verify)
        ended = Skill("stop", lambda view: {}, lambda params: Action("stop"), verify)
        for skills in [(one, two), (broken,), (ended,)]:
            with self.subTest(names=[s.name for s in skills]):
                agent = GUIHorizon(self.predictor, skills=skills)
                result = agent.run("test", device=self.device)
                self.assertEqual(result.last_action.kind, "tap")
        propose.assert_not_called()
        verify.assert_not_called()
        self.device.execute.assert_not_called()

    def test_unverified_skill_disables_further_takeover(self):
        for verdict in (False, RuntimeError("unavailable")):
            with self.subTest(verdict=verdict):
                verify = Mock(side_effect=[verdict])
                skill = Skill("back", lambda view: {}, lambda params: Action("back"), verify)
                self.agent = GUIHorizon(self.predictor, skills=[skill])
                self.predictor.predict_raw.return_value = STOP
                self.device.execute.reset_mock()
                result = self.live()
                self.assertEqual((result.reason, result.steps), ("model_stop", 1))
                verify.assert_called_once()
                self.device.execute.assert_called_once()
                self.assertEqual(self.predictor.predict_raw.call_args.args[2], [json.loads(BACK)])

    def test_trace_contains_only_control_metadata(self):
        self.predictor.predict_raw.return_value = '{"action":"TYPE","text":"sample value"}'
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "trace.jsonl"
            with self.assertLogs("guihorizon", level="INFO") as logs:
                self.live("sample task", max_steps=1, trace_path=path)
            record = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(
                record,
                dict(
                    step=1,
                    version=1,
                    source="model",
                    kind="type",
                    screen_changed=False,
                    skill_verified=None,
                ),
            )
            self.assertNotIn("sample", " ".join(logs.output))
            if os.name == "posix":
                self.assertEqual(path.stat().st_mode & 0o077, 0)
            with self.assertRaises(FileExistsError):
                self.live(max_steps=1, trace_path=path)
            self.device.execute.assert_called_once()
