"""Task revisions, context bounds and explicit snapshots."""

import json
import os
import tempfile
import unittest
from pathlib import Path

from guihorizon import Action, TaskState, TaskUpdate


class MemoryTests(unittest.TestCase):
    def test_revision(self):
        state = TaskState("Find a tile", ("Do not save",), history_limit=2)
        for kind in ("home", "back", "wait"):
            state.record(Action(kind))
        state.revise("Find the blue tile")
        self.assertEqual(state.executed, 3)
        self.assertEqual(state.version, 2)
        self.assertEqual(state.history, [Action("back"), Action("wait")])
        self.assertEqual(state.instruction, "Find the blue tile\n约束：Do not save")
        state.revise("Go home", constraints=())
        self.assertEqual(state.instruction, "Go home")
        with self.assertRaises(ValueError):
            state.revise("")
        self.assertEqual(state.version, 3)
        with self.assertRaises(ValueError):
            state.record(Action("stop"))

    def test_follow_ups_are_bounded_and_preserved_across_resume(self):
        state = TaskState("Find a train")
        state.apply_update(TaskUpdate("After 8"))
        state.apply_update(TaskUpdate("Direct only"))
        self.assertEqual(state.task, "Find a train\n补充要求：After 8\n补充要求：Direct only")
        with self.assertRaises(ValueError):
            state.apply_update(TaskUpdate("x" * 4096))
        self.assertEqual(state.version, 3)
        state.binding = "a" * 64
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "state.json"
            state.save(file)
            self.assertEqual(state, TaskState.load(file))

    def test_invalid_feedback_cannot_replace_goal(self):
        state = TaskState("Keep this")
        with self.assertRaises(ValueError):
            state.apply_update(TaskUpdate("  "))
        with self.assertRaises(TypeError):
            state.apply_update(TaskUpdate("Other", replace_goal="False"))
        self.assertEqual((state.task, state.version), ("Keep this", 1))

    def test_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            state = TaskState("test")
            with self.assertRaises(ValueError):
                state.save(path)
            state.binding = "a" * 64
            state.record(Action("tap", x=0.4, y=0.6))
            state.save(path)
            if os.name == "posix":
                self.assertEqual(path.stat().st_mode & 0o077, 0)
            self.assertEqual(TaskState.load(path), state)
            with self.assertRaises(FileExistsError):
                state.save(path)
            state.uncertain = True
            with self.assertRaises(ValueError):
                state.save(path)
            raw = json.loads(path.read_text())
            for changes in (
                {"uncertain": True},
                {"binding": None},
                {"executed": -1},
                {"history": []},
            ):
                path.write_text(json.dumps({**raw, **changes}))
                with self.subTest(changes=changes), self.assertRaises(ValueError):
                    TaskState.load(path)
