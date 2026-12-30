"""Refuse unsafe invocations before model loading."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from guihorizon.cli import _screen_goal, main
from guihorizon.experience import SkillMemory
from guihorizon.memory import TaskState
from guihorizon.skills import Observation


class CliTests(unittest.TestCase):
    def test_early_errors(self):
        for cmd in (
            ["predict", "--model", "absent", "--image", "absent.png", "--instruction", "tap"],
            ["run", "--model", "absent", "--execute", "--task", "tap"],
            ["run", "--model", "absent", "--execute", "--dry-run", "--task", "tap"],
            ["run", "--model", "absent", "--max-steps", "0", "--task", "tap"],
        ):
            with (
                self.subTest(cmd=cmd),
                redirect_stderr(io.StringIO()),
                patch("sys.stdin", io.StringIO("EXECUTE\n")),
                self.assertRaises(SystemExit) as raised,
            ):
                main(cmd)
            self.assertEqual(raised.exception.code, 2)

    def assert_output_rejected(self, *options, execute=True):
        errors = io.StringIO()
        with (
            redirect_stderr(errors),
            patch("sys.stdin.isatty", return_value=True),
            patch("guihorizon.cli.AndroidDevice") as device,
            patch(
                "guihorizon.cli.load_predictor", side_effect=RuntimeError("model loaded")
            ) as load,
            self.assertRaises(SystemExit) as raised,
        ):
            mode = "--execute" if execute else "--dry-run"
            main(["run", "--model", "unused", "--task", "tap", mode, *map(str, options)])
        self.assertEqual(raised.exception.code, 2)
        device.assert_not_called()
        load.assert_not_called()
        return errors.getvalue()

    def test_same_output_rejected_before_live_run(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            child = root / "child"
            child.mkdir()
            output = root / "result"
            for alias in (output, child / ".." / "result", os.path.relpath(output)):
                with self.subTest(alias=alias):
                    error = self.assert_output_rejected("--trace", output, "--save-state", alias)
                    self.assertIn("--trace", error)
                    self.assertIn("--save-state", error)
                    self.assertFalse(output.exists())

    def test_output_alias_and_dangling_symlink(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            alias = root / "alias"
            link = root / "dangling"
            try:
                alias.symlink_to(root, target_is_directory=True)
                link.symlink_to(root / "missing")
            except (NotImplementedError, OSError) as exc:
                self.skipTest(f"Symlinks unavailable: {exc}")
            self.assert_output_rejected(
                "--trace", alias / "result", "--save-state", root / "result"
            )
            for flag in ("--trace", "--save-state"):
                with self.subTest(flag=flag):
                    self.assertIn(flag, self.assert_output_rejected(flag, link))
            self.assertTrue(link.is_symlink())
            self.assertFalse((root / "missing").exists())
            self.assertFalse((root / "result").exists())

    def test_occupied_or_unusable_output_rejected_early(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            used = root / "used"
            used.write_bytes(b"original")
            for flag in ("--trace", "--save-state"):
                for target in (root, used, root / "missing" / "out", used / "out"):
                    with self.subTest(flag=flag, target=target):
                        self.assertIn(flag, self.assert_output_rejected(flag, target))
                with patch("guihorizon.cli.os.access", return_value=False):
                    self.assertIn(flag, self.assert_output_rejected(flag, root / "new"))
                other = "--save-state" if flag == "--trace" else "--trace"
                self.assert_output_rejected(other, root / "new", flag, used)
            self.assertEqual(used.read_bytes(), b"original")
            self.assertFalse((root / "new").exists())

    def test_distinct_private_outputs_and_late_collision(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch("guihorizon.cli.AndroidDevice") as device,
            patch("guihorizon.cli.load_predictor") as load,
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()),
        ):
            device.return_value.serial = "fake"
            device.return_value.screenshot.return_value = Image.new("RGB", (24, 32))
            load.return_value.predict_raw.return_value = '{"action":"STOP"}'
            trace = Path(folder) / "result"
            state = Path(folder) / "snapshots" / "result"
            state.parent.mkdir()
            args = ["run", "--model", "unused", "--task", "tap"]
            self.assertEqual(main([*args, "--trace", str(trace), "--save-state", str(state)]), 0)
            self.assertEqual(trace.read_bytes(), b"")
            self.assertEqual(json.loads(state.read_text(encoding="utf-8"))["task"], "tap")
            if os.name == "posix":
                for path in (trace, state):
                    self.assertEqual(path.stat().st_mode & 0o077, 0)
            for flag in ("--trace", "--save-state"):
                late = Path(folder) / flag

                def race(_, path=late):
                    path.write_bytes(b"other process")
                    return load.return_value

                load.side_effect = race
                with self.subTest(flag=flag), self.assertRaises(SystemExit) as raised:
                    main([*args, flag, str(late)])
                self.assertEqual(raised.exception.code, 2)
                self.assertEqual(late.read_bytes(), b"other process")

    def test_skill_options_require_an_explicit_scope_and_verified_live_save(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            out = root / "skills.json"
            screen = root / "screen.png"
            Image.new("RGB", (24, 32)).save(screen)
            for options in (
                ("--skill-memory", root / "old"),
                ("--save-skills", out, "--goal-screen", screen),
                ("--skill-memory", root / "old", "--skill-scope", "  "),
                ("--skill-scope", "settings"),
            ):
                with self.subTest(options=options):
                    self.assertIn("--skill-scope", self.assert_output_rejected(*options))
            save = ["--skill-scope", "settings", "--save-skills", out]
            self.assertIn("--goal-screen", self.assert_output_rejected(*save))
            error = self.assert_output_rejected(*save, "--goal-screen", screen, execute=False)
            self.assertIn("--execute", error)
            self.assertFalse(out.exists())

    def test_goal_screen_must_decode_before_device_or_model_initialization(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            invalid = root / "empty.png"
            invalid.write_bytes(b"invalid")
            animated = root / "animated.gif"
            Image.new("RGB", (4, 4)).save(
                animated, save_all=True, append_images=[Image.new("RGB", (4, 4), "white")]
            )
            for path in (root, root / "missing.png", invalid, animated):
                with self.subTest(path=path):
                    self.assertIn(
                        "--goal-screen", self.assert_output_rejected("--goal-screen", path)
                    )

    def test_goal_requires_exact_rgb_and_size_even_when_pixel_counts_match(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch("guihorizon.cli.AndroidDevice") as device,
            patch("guihorizon.cli.load_predictor") as load,
        ):
            screen = Path(folder) / "goal.png"
            target = Image.new("RGB", (120, 200), "white")
            target.paste("blue", (50, 40, 71, 61))
            target.convert("RGBA").save(screen)
            # The same icon in another row preserves the color and edge histograms.
            shifted = Image.new("RGB", target.size, "white")
            shifted.paste("blue", (50, 140, 71, 161))
            resized = Image.frombytes("RGB", (200, 120), target.tobytes())
            device.return_value.serial = "fake"
            load.return_value.predict_raw.return_value = '{"action":"STOP"}'
            for frame, reason, code in (
                (target, "verified", 0),
                (shifted, "unverified_stop", 1),
                (resized, "unverified_stop", 1),
            ):
                with (
                    self.subTest(reason=reason, size=frame.size),
                    redirect_stdout(io.StringIO()) as out,
                ):
                    device.return_value.screenshot.return_value = frame
                    args = [
                        "run",
                        "--model",
                        "unused",
                        "--task",
                        "tap",
                        "--goal-screen",
                        str(screen),
                    ]
                    self.assertEqual(main(args), code)
                    self.assertEqual(json.loads(out.getvalue()), {"reason": reason, "steps": 0})
            device.return_value.execute.assert_not_called()
            self.assertEqual(load.return_value.predict_raw.call_count, 2)

    def test_revised_task_cannot_verify_or_learn_from_the_previous_goal_screen(self):
        for reply in ("ADD use the new panel", "REPLACE open settings", "REPLACE open panel"):
            with (
                self.subTest(reply=reply),
                tempfile.TemporaryDirectory() as folder,
                patch("sys.stdin", io.StringIO(f"{reply}\nEXECUTE\n")),
                patch("sys.stdin.isatty", return_value=True),
                patch("guihorizon.cli.AndroidDevice") as device,
                patch("guihorizon.cli.load_predictor") as load,
                patch("guihorizon.agent.time.sleep"),
                redirect_stderr(io.StringIO()),
                redirect_stdout(io.StringIO()) as out,
            ):
                root = Path(folder)
                goal, state, skills = root / "goal.png", root / "state", root / "skills"
                before = Image.new("RGB", (121, 201), "white")
                before.paste("blue", (50, 40, 71, 61))
                after = Image.new("RGB", before.size, "white")
                after.paste("green", (50, 140, 71, 161))
                after.save(goal)
                device.return_value.serial = "synthetic"
                device.return_value.screenshot.side_effect = [before, before, before, after, after]
                tap = '{"action":"CLICK","touch_coord":[500,250]}'
                load.return_value.predict_raw.side_effect = [tap, tap, '{"action":"STOP"}']
                base = ["run", "--model", "unused", "--goal-screen", str(goal)]
                live = ["--execute", "--task", "open panel", "--save-state", str(state)]
                save = ["--skill-scope", "panel", "--save-skills", str(skills)]
                self.assertEqual(main([*base, *live, *save]), 1)
                self.assertEqual(
                    json.loads(out.getvalue()), {"reason": "unverified_stop", "steps": 1}
                )
                self.assertEqual(SkillMemory.load(skills, scope="panel").summary()["candidates"], 0)
                self.assertEqual(TaskState.load(state).version, 2)
                # A fresh invocation explicitly supplies a goal for the resumed version.
                with redirect_stdout(io.StringIO()) as resumed:
                    self.assertEqual(main([*base, "--resume", str(state)]), 0)
                    self.assertEqual(
                        json.loads(resumed.getvalue()), {"reason": "verified", "steps": 0}
                    )
                device.return_value.execute.assert_called_once()
                self.assertEqual(load.return_value.predict_raw.call_count, 3)

    def test_goal_screen_checks_the_full_instruction_at_the_same_version(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "goal.png"
            image = Image.new("RGB", (32, 64))
            image.save(path)
            state = TaskState("open panel", constraints=("stay offline",))
            goal = _screen_goal(path, state)
            self.assertTrue(goal(Observation(state.instruction, image, (), state.version)))
            self.assertFalse(goal(Observation(state.task, image, (), state.version)))

    def test_skill_paths_reject_output_aliases_and_existing_hard_links(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            child = root / "child"
            child.mkdir()
            screen = root / "goal.png"
            Image.new("RGB", (24, 32)).save(screen)
            common = ["--skill-scope", "settings", "--goal-screen", screen]
            for flag in ("--trace", "--save-state"):
                error = self.assert_output_rejected(
                    *common, flag, root / "new", "--save-skills", child / ".." / "new"
                )
                self.assertIn(flag, error)
                self.assertIn("--save-skills", error)
            self.assertFalse((root / "new").exists())
            source = root / "source"
            source.write_bytes(b"original")
            alias = child / "alias"
            try:
                os.link(source, alias)
            except (NotImplementedError, OSError) as exc:
                self.skipTest(f"Hard links unavailable: {exc}")
            for dest in (source, alias, screen):
                error = self.assert_output_rejected(
                    *common, "--skill-memory", source, "--save-skills", dest
                )
                self.assertIn("--save-skills", error)
            self.assertEqual(source.read_bytes(), b"original")

    def test_live_skill_snapshot_can_be_previewed_and_saved_to_a_new_path(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch("sys.stdin.isatty", return_value=True),
            patch("guihorizon.cli.AndroidDevice") as device,
            patch("guihorizon.cli.load_predictor") as load,
            patch("guihorizon.cli._approve", return_value=True) as approve,
            patch("guihorizon.agent.time.sleep"),
        ):
            root = Path(folder)
            source, dest = root / "first.json", root / "next.json"
            before = Image.new("RGB", (121, 201), "white")
            before.paste("blue", (50, 40, 71, 61))
            after = Image.new("RGB", before.size, "white")
            after.paste("green", (50, 140, 71, 161))
            goal = root / "goal.png"
            after.save(goal)
            target = device.return_value
            target.serial = "synthetic"
            target.screenshot.side_effect = [before, before, after, before, before, before, after]
            load.return_value.predict_raw.return_value = (
                '{"action":"CLICK","touch_coord":[500,250]}'
            )
            args = ["run", "--model", "unused", "--task", "open panel", "--skill-scope", "panel"]
            live = ["--execute", "--max-steps", "1", "--goal-screen", str(goal)]
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main([*args, *live, "--save-skills", str(source)]), 0)
                self.assertEqual(json.loads(out.getvalue()), {"reason": "verified", "steps": 1})
            original = source.read_bytes()
            self.assertEqual(SkillMemory.load(source, scope="panel").summary()["candidates"], 1)
            read = [*args, "--skill-memory", str(source)]
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main(read), 0)
                self.assertEqual(json.loads(out.getvalue())["reason"], "preview")
            approve.assert_called_once()
            target.execute.assert_called_once()
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main([*read, *live, "--save-skills", str(dest)]), 0)
                self.assertEqual(json.loads(out.getvalue()), {"reason": "verified", "steps": 1})
            self.assertEqual((approve.call_count, target.execute.call_count), (2, 2))
            self.assertEqual(source.read_bytes(), original)
            self.assertEqual(SkillMemory.load(dest, scope="panel").summary()["ready"], 1)
            if os.name == "posix":
                self.assertEqual(dest.stat().st_mode & 0o077, 0)
            self.assert_output_rejected("--skill-memory", source, "--skill-scope", "other")

            # A learned icon moves to another row. Its new location still requires consent.
            moved = Image.new("RGB", before.size, "white")
            moved.paste("blue", (50, 140, 71, 161))
            target.screenshot.side_effect = [moved, moved, after]
            load.return_value.predict_raw.reset_mock()
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main([*args, *live, "--skill-memory", str(dest), "--metrics"]), 0)
                self.assertEqual(json.loads(out.getvalue())["metrics"]["executions"]["skill"], 1)
            load.return_value.predict_raw.assert_not_called()
            self.assertEqual((approve.call_count, target.execute.call_count), (3, 3))
            self.assertEqual(int(approve.call_args.args[0].y * moved.height), 150)
            self.assertEqual(approve.call_args.args[0], target.execute.call_args.args[0])

    def test_model_stop_after_a_tap_cannot_teach_an_unverified_transition(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch("sys.stdin.isatty", return_value=True),
            patch("guihorizon.cli.AndroidDevice") as device,
            patch("guihorizon.cli.load_predictor") as load,
            patch("guihorizon.cli._approve", return_value=True),
            patch("guihorizon.agent.time.sleep"),
            redirect_stdout(io.StringIO()) as out,
        ):
            goal = Path(folder) / "goal.png"
            snapshot = Path(folder) / "skills.json"
            before = Image.new("RGB", (121, 201), "white")
            before.paste("blue", (50, 40, 71, 61))
            after = Image.new("RGB", before.size, "white")
            after.paste("green", (50, 140, 71, 161))
            expected = Image.new("RGB", before.size, "white")
            expected.paste("green", (50, 40, 71, 61))
            expected.save(goal)
            device.return_value.serial = "synthetic"
            device.return_value.screenshot.side_effect = [before, before, after]
            load.return_value.predict_raw.side_effect = [
                '{"action":"CLICK","touch_coord":[500,250]}',
                '{"action":"STOP"}',
            ]
            args = ["run", "--model", "unused", "--execute", "--task", "open panel"]
            args.extend(["--skill-scope", "panel", "--goal-screen", str(goal)])
            self.assertEqual(main([*args, "--save-skills", str(snapshot)]), 1)
            self.assertEqual(json.loads(out.getvalue()), {"reason": "unverified_stop", "steps": 1})
            summary = SkillMemory.load(snapshot, scope="panel").summary()
            self.assertEqual((summary["ready"], summary["candidates"]), (0, 0))

    def test_missing_or_malformed_skill_memory_is_rejected_before_device_access(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "memory.json"
            args = ["--skill-memory", path, "--skill-scope", "panel"]
            self.assertIn("--skill-memory", self.assert_output_rejected(*args))
            path.write_bytes(b"not json")
            self.assert_output_rejected(*args)
            self.assertEqual(path.read_bytes(), b"not json")

    def test_skill_save_never_clobbers_a_file_created_after_preflight(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch("sys.stdin.isatty", return_value=True),
            patch("guihorizon.cli.AndroidDevice") as device,
            patch("guihorizon.cli.load_predictor") as load,
            redirect_stderr(io.StringIO()),
        ):
            screen = Path(folder) / "goal.png"
            snapshot = Path(folder) / "skills.json"
            frame = Image.new("RGB", (64, 80), "white")
            frame.save(screen)
            device.return_value.serial = "synthetic"
            device.return_value.screenshot.return_value = frame

            def create_conflict(_):
                snapshot.write_bytes(b"reserved")
                return load.return_value

            load.side_effect = create_conflict
            args = ["run", "--model", "unused", "--execute", "--task", "tap"]
            args.extend(["--skill-scope", "panel", "--goal-screen", str(screen)])
            with self.assertRaises(SystemExit) as raised:
                main([*args, "--save-skills", str(snapshot)])
            self.assertEqual(raised.exception.code, 2)
            self.assertEqual(snapshot.read_bytes(), b"reserved")
            device.return_value.execute.assert_not_called()
