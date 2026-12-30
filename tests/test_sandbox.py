"""Exercise the real planner, skill registry and host verifier without Android."""

import unittest

from PIL import Image

from guihorizon import Action, GUIHorizon
from guihorizon.sandbox import PROMPT, PixelPolicy, SettingsDevice, goal_reached, run_demo


class SandboxTests(unittest.TestCase):
    def test_normal_uses_two_verified_skills_and_a_pixel_prediction(self):
        events = []
        demo = run_demo(on_event=events.append, max_steps=3)
        self.assertEqual(demo.result.reason, "verified")
        self.assertEqual(demo.result.state.instruction, PROMPT)
        self.assertEqual((demo.page, demo.dark_theme), ("settings", True))
        self.assertEqual((demo.result.steps, demo.approvals, demo.predictor_calls), (3, 3, 1))
        self.assertEqual(
            [e.outcome for e in events if e.phase == "execution"],
            ["skill_verified", "skill_verified", "executed"],
        )

    def test_stale_approval_discards_previous_coordinates(self):
        frames = []
        demo = run_demo("stale", on_frame=lambda *row: frames.append(row))
        self.assertEqual((demo.result.reason, demo.approvals), ("verified", 4))
        self.assertEqual([step for _, _, step in frames], [0, 0, 1, 2, 3])
        self.assertEqual([a for _, a, _ in frames if a], demo.result.state.history)
        policy = GUIHorizon(PixelPolicy())
        old, new = (policy.predict(frame, PROMPT) for frame, _, _ in frames[:2])
        self.assertNotEqual(old, new)
        self.assertEqual(new, demo.result.state.history[0])
        self.assertNotIn(old, demo.result.state.history)

    def test_failed_postcondition_disables_next_matching_skill(self):
        events = []
        demo = run_demo("failed-skill", on_event=events.append)
        self.assertEqual(demo.result.reason, "verified")
        self.assertEqual((demo.result.steps, demo.predictor_calls), (4, 3))
        self.assertEqual(
            [e.outcome for e in events if e.phase == "execution"],
            ["skill_failed", "executed", "executed", "executed"],
        )

    def test_budget_distinguishes_replanning_from_dispatch(self):
        stale = run_demo("stale", max_steps=1)
        self.assertEqual((stale.result.reason, stale.result.steps), ("stale", 0))
        intermediate = run_demo(max_steps=2)
        self.assertEqual(intermediate.result.reason, "step_limit")
        self.assertEqual((intermediate.page, intermediate.dark_theme), ("display", True))
        with self.assertRaises(ValueError):
            run_demo("other")

    def test_goal_requires_both_preference_and_return_to_settings(self):
        device = SettingsDevice()
        policy = GUIHorizon(PixelPolicy())
        self.assertFalse(goal_reached(device))
        for expected in (False, False, True):
            screen = device.screenshot()
            action = policy.predict(screen, PROMPT, [Action("home")] * 5)
            device.execute(action, expected_size=screen.size)
            self.assertEqual(goal_reached(device), expected)

    def test_unrecognized_or_ambiguous_screen_and_wrong_instruction(self):
        policy = GUIHorizon(PixelPolicy())
        screen = SettingsDevice().screenshot()
        self.assertEqual(policy.predict(screen, "Change volume").kind, "stop")
        self.assertEqual(policy.predict(Image.new("RGB", screen.size), PROMPT).kind, "stop")
        screen.paste(screen.crop((30, 250, 80, 310)), (30, 330))
        self.assertEqual(policy.predict(screen, PROMPT).kind, "stop")

    def test_device_hit_testing_and_snapshot_isolation(self):
        device = SettingsDevice()
        frame = device.screenshot()
        size = frame.size
        with self.assertRaises(ValueError):
            device.execute(Action("home"), expected_size=size)
        with self.assertRaises(ValueError):
            device.execute(Action("tap", x=0.5, y=0.5), expected_size=size[::-1])
        previous = GUIHorizon(PixelPolicy()).predict(frame, PROMPT)
        device.reorder()
        device.execute(previous, expected_size=size)
        self.assertEqual(device.page, "settings")
        self.assertFalse(device.dark_theme)

        def overwrite(frame, action, step):
            frame.paste("black", (0, 0, *frame.size))

        self.assertEqual(run_demo(on_frame=overwrite).result.reason, "verified")
