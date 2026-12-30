"""End-to-end acceptance checks for opt-in, verified skill learning."""

import json
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

from PIL import Image

from guihorizon import (
    Action,
    GUIHorizon,
    Observation,
    RunMetrics,
    Skill,
    SkillMemory,
    TaskState,
    TaskUpdate,
)
from guihorizon.sandbox import PROMPT, PixelPolicy, SettingsDevice, goal_reached


def view(device):
    return Observation(PROMPT, device.screenshot(), (), 1)


class ExperienceTests(unittest.TestCase):
    def setUp(self):
        self.bank = SkillMemory(scope="system-settings")
        self.home = view(SettingsDevice())

    def _run(self, device=None, *, skills=(), **kwargs):
        device = device or SettingsDevice()
        policy = PixelPolicy()
        metrics = RunMetrics()
        options = {
            "device": device,
            "dry_run": False,
            "confirm": lambda *_: True,
            "goal": lambda _: goal_reached(device),
            "experience": self.bank,
            "settle_seconds": 0,
            "max_steps": 8,
            "on_event": metrics,
        }
        options.update(kwargs)
        result = GUIHorizon(policy, skills=skills).run(PROMPT, **options)
        return result, policy.calls, metrics.summary()

    def _train(self):
        for _ in range(2):
            result, calls, _ = self._run(max_steps=3)
            self.assertEqual((result.reason, calls), ("verified", 3))

    def test_separate_verified_runs_then_rebind_every_step(self):
        self._run()
        self.assertFalse(self.bank.plan(self.home))
        self.assertEqual(self.bank.summary()["candidates"], 3)
        self._run()
        route = self.bank.plan(self.home)
        self.assertEqual(len(route), 3)
        self.assertEqual([r.effect for r in route[:-1]], [r.page for r in route[1:]])
        self.assertEqual(self.bank.plan(self.home, limit=1), route[:1])
        with self.assertRaises(ValueError):
            self.bank.plan(self.home, limit=True)
        device = SettingsDevice()
        device.reorder()
        confirm = Mock(return_value=True)
        result, calls, metrics = self._run(device, confirm=confirm)
        self.assertEqual((result.reason, result.steps, calls), ("verified", 3, 0))
        self.assertEqual(metrics["executions"], {"model": 0, "skill": 3})
        self.assertEqual(confirm.call_count, 3)
        self.assertEqual(int(confirm.call_args_list[0].args[0].y * 640), 357)
        self.assertEqual(self.bank.plan(self.home), route)

    def test_quarantine_only_failed_edge_and_require_fresh_evidence(self):
        self._train()
        result, calls, metrics = self._run(SettingsDevice(show_tip=True))
        self.assertEqual((result.reason, result.steps, calls), ("verified", 4, 3))
        self.assertEqual(metrics["fallbacks"], 1)
        self.assertEqual(
            self.bank.summary(), dict(ready=2, candidates=0, quarantined=1, failures=1)
        )
        for _ in range(2):
            self.assertFalse(self.bank.plan(self.home))
            # A valid suffix remains reusable even with the first edge withdrawn.
            _, calls, _ = self._run()
            self.assertEqual(calls, 1)
        self.assertEqual(len(self.bank.plan(self.home)), 3)
        self.assertEqual(self.bank.summary()["failures"], 1)

    def test_preview_denial_and_reordered_screen_never_reuse_approval(self):
        self._train()
        device = SettingsDevice()
        for opts, reason in [
            ({"dry_run": True}, "preview"),
            ({"confirm": lambda *_: False}, "declined"),
        ]:
            result, calls, _ = self._run(device, **opts)
            self.assertEqual((result.reason, result.steps, calls), (reason, 0, 0))
        review = Mock(side_effect=[True, False])

        def refresh(action, observation):
            if not review.called:
                device.reorder()
            return review(action, observation)

        result, calls, _ = self._run(device, confirm=refresh)
        self.assertEqual((result.reason, result.steps, calls), ("declined", 0, 0))
        self.assertNotEqual(review.call_args_list[0].args[0], review.call_args_list[1].args[0])
        self.assertEqual(self.bank.summary()["failures"], 0)

    def test_model_stop_incomplete_goal_and_explicit_skills_cannot_train(self):
        for goal, reason in [(None, "model_stop"), (lambda _: False, "unverified_stop")]:
            pred = Mock()
            pred.predict_raw.side_effect = [
                '{"action":"CLICK","touch_coord":[148,433]}',
                '{"action":"STOP"}',
            ]
            result = GUIHorizon(pred).run(
                PROMPT,
                device=SettingsDevice(),
                dry_run=False,
                confirm=lambda *_: True,
                settle_seconds=0,
                goal=goal,
                experience=self.bank,
            )
            self.assertEqual((result.steps, result.reason), (1, reason))
        result, _, _ = self._run(max_steps=2)
        self.assertEqual(result.reason, "step_limit")
        self.assertEqual(sum(self.bank.summary().values()), 0)
        manual = self._manual_skill()
        self._run(skills=(manual,))
        self.assertEqual(self.bank.summary()["candidates"], 2)

    def _manual_skill(self):
        return Skill(
            "manual",
            lambda v: {} if not v.history else None,
            lambda _: Action("tap", x=0.148, y=0.433),
            lambda *_: True,
        )

    def test_collision_with_registered_skill_defers_to_predictor(self):
        self._train()
        result, calls, _ = self._run(skills=(self._manual_skill(),))
        self.assertEqual((result.reason, calls), ("verified", 1))

    def test_revision_discard_and_instruction_isolation(self):
        # Replace with identical text to isolate the version guard.
        review = Mock(side_effect=[True, TaskUpdate(PROMPT, replace_goal=True), True, True])
        result, _, _ = self._run(confirm=review)
        self.assertEqual((result.reason, result.state.version), ("verified", 2))
        self.assertEqual(self.bank.summary()["candidates"], 2)
        self._run()
        self.assertFalse(self.bank.plan(self.home))
        self._run()
        self.assertTrue(self.bank.plan(self.home))
        different = TaskState(PROMPT, constraints=("Do not change the preference",))
        self.assertFalse(self.bank.plan(replace(self.home, instruction=different.instruction)))

    def test_identical_votes_do_not_multiply_and_conflicting_votes_abstain(self):
        policy = GUIHorizon(PixelPolicy())
        action = policy.predict(self.home.screen, PROMPT)
        device = SettingsDevice()
        device.execute(action, expected_size=self.home.screen.size)
        after = view(device)
        ep = self.bank.begin()
        for _ in range(5):
            ep.record(self.home, action, after)
        ep.commit()
        ep.commit()
        self.assertEqual(self.bank.summary()["candidates"], 1)
        tip = SettingsDevice(show_tip=True)
        tip.execute(action, expected_size=self.home.screen.size)
        ep = self.bank.begin()
        ep.record(self.home, action, after)
        ep.record(self.home, action, view(tip))
        ep.commit()
        self.assertEqual(self.bank.summary()["quarantined"], 1)
        for _ in range(2):
            ep = self.bank.begin()
            ep.record(self.home, action, view(tip))
            ep.commit()
        self.assertEqual(len(self.bank.plan(self.home)), 1)
        # A contradictory new demonstration cannot immediately replace the rule.
        ep = self.bank.begin()
        ep.record(self.home, action, after)
        ep.commit()
        self.assertFalse(self.bank.plan(self.home))

    def test_late_revision_cannot_lend_credit_to_a_previous_goal(self):
        for _ in range(2):
            state = TaskState(PROMPT)

            def revise(event, state=state):
                if event.phase == "execution":
                    state.revise("Only open the Display page")

            result = GUIHorizon(PixelPolicy()).run(
                state,
                device=SettingsDevice(),
                confirm=lambda *_: True,
                goal=lambda obs: obs.version == 2,
                experience=self.bank,
                on_event=revise,
                dry_run=False,
                settle_seconds=0,
            )
            self.assertEqual((result.reason, result.steps), ("verified", 1))
        self.assertFalse(sum(self.bank.summary().values()))

    def test_backtracking_erases_the_failed_detour_even_if_a_skill_returns(self):
        action = GUIHorizon(PixelPolicy()).predict(self.home.screen, PROMPT)
        dev = SettingsDevice(show_tip=True)
        dev.execute(action, expected_size=self.home.screen.size)
        tip = view(dev)
        for predicted in (False, True):
            ep = self.bank.begin()
            ep.record(self.home, action, tip)
            ep.record(tip, Action("back"), self.home, predicted=predicted)
            ep.commit()
        self.assertFalse(sum(self.bank.summary().values()))

    def test_off_center_tap_follows_the_approved_part_of_the_icon(self):
        a = Image.new("RGB", (200, 200), "white")
        b = a.copy()
        a.paste("blue", (25, 25, 46, 46))
        b.paste("blue", (100, 100, 121, 121))
        for _ in range(2):
            ep = self.bank.begin()
            ep.record(replace(self.home, screen=a), Action("tap", x=0.15, y=0.2), self.home)
            ep.commit()
        binding = self.bank.begin().skill.match(replace(self.home, screen=b))
        self.assertEqual((int(binding["x"] * 200), int(binding["y"] * 200)), (105, 115))

    def test_adjacent_blank_pixel_does_not_teach_an_icon_tap(self):
        frame = Image.new("RGB", (721, 721), "white")
        frame.paste("blue", (96, 96, 105, 105))
        for _ in range(2):
            ep = self.bank.begin()
            ep.record(replace(self.home, screen=frame), Action("tap", x=0.131, y=0.139), self.home)
            ep.commit()
        self.assertFalse(sum(self.bank.summary().values()))

    def test_non_taps_off_center_no_change_and_different_versions_excluded(self):
        ep = self.bank.begin()
        action = GUIHorizon(PixelPolicy()).predict(self.home.screen, PROMPT)
        device = SettingsDevice()
        device.execute(action, expected_size=self.home.screen.size)
        after = view(device)
        for other in [
            Action("type", text="private"),
            Action("tap", x=0.75, y=0.75),
            Action("back"),
        ]:
            ep.record(self.home, other, after)
        ep.record(self.home, action, self.home)
        ep.record(self.home, action, replace(after, version=2))
        ep.commit()
        self.assertFalse(sum(self.bank.summary().values()))

    def test_snapshot_is_private_data_only_and_scope_bound(self):
        self._train()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "skills.json"
            self.bank.save(path)
            if os.name == "posix":
                self.assertEqual(path.stat().st_mode & 0o077, 0)
            with self.assertRaises(FileExistsError):
                self.bank.save(path)
            with self.assertRaises(ValueError):
                SkillMemory.load(path, scope="other")
            self.assertNotIn(PROMPT, path.read_text())
            self.assertNotIn("system-settings", path.read_text())
            data = json.loads(path.read_text())
            for row in data["edges"]:
                self.assertEqual(
                    set(row),
                    {"task", "page", "anchor", "effect", "u", "v", "confirmations", "failures"},
                )
            restored = SkillMemory.load(path, scope="system-settings")
            self.assertEqual(restored.plan(self.home), self.bank.plan(self.home))
            self.assertEqual(self._run(experience=restored)[1], 0)

    def test_reject_malformed_snapshots_and_decline_cycles(self):
        with self.assertRaises(ValueError):
            SkillMemory(scope=" ")
        self._train()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "skills.json"
            self.bank.save(path)
            data = json.loads(path.read_text())
            row = data["edges"][0]
            malformed = [
                dict(row, confirmations=True),
                dict(row, anchor="bad"),
                dict(row, text="text"),
                dict(row, failures=-1),
            ]
            for rows in [[row, row], [row] * 1025, *[[bad] for bad in malformed]]:
                path.write_text(json.dumps(dict(data, edges=rows)))
                with self.assertRaises(ValueError):
                    SkillMemory.load(path, scope="system-settings")
            path.write_bytes(b" " * 1_000_001)
            with self.assertRaises(ValueError):
                SkillMemory.load(path, scope="system-settings")
            start, _, end = self.bank.plan(self.home)
            for row in data["edges"]:
                if row["page"] == end.page:
                    row["effect"] = start.page
            path.write_text(json.dumps(data))
            restored = SkillMemory.load(path, scope="system-settings")
            self.assertFalse(restored.plan(self.home))
