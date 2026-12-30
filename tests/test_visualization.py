"""Offline report layout, action attribution and privacy boundaries."""

import base64
import io
import os
import re
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from guihorizon import Action, RunEvent
from guihorizon.sandbox import PROMPT, run_demo
from guihorizon.visualization import write_demo_report


class VisualizationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "demo.html"

    def render(self, scenario, budget=8):
        frames, events = [], []
        run_demo(
            scenario,
            max_steps=budget,
            on_frame=lambda *frame: frames.append(frame),
            on_event=events.append,
        )
        write_demo_report(self.path, frames, events)
        doc = self.path.read_text(encoding="utf-8")
        self.assertNotIn(PROMPT, doc)
        self.assertEqual(doc.count("<li>"), len(events))
        return doc

    def test_refresh_and_contacts_use_the_pre_action_frame(self):
        doc = self.render("stale")
        self.assertIn("Goal verified", doc)
        self.assertIn("<dt>Replans</dt><dd>1</dd>", doc)
        self.assertIn("Visual policy", doc)
        self.assertIn("Tap Display", doc)
        self.assertIn("Tap Dark theme", doc)
        self.assertIn("Tap Back", doc)
        cards = re.findall(r"<section [^>]+>(.*?)</section>", doc, re.S)
        self.assertEqual(len(cards), 4)
        self.assertIn("No input was sent", cards[0])
        self.assertNotIn('class="point"', cards[0])
        for index, card in enumerate(cards, 1):
            self.assertIn(f'href="#step-{index}"', doc)
            before, after = re.findall(r"<figure>(.*?)</figure>", card, re.S)
            self.assertNotIn('class="point"', after)
            self.assertEqual(before.count('class="point"'), int(index > 1))
        # The refreshed Display row has moved down one slot.
        self.assertIn("top:55.", cards[1])

    def test_failed_skill_is_visible_and_distinct_from_the_goal(self):
        with self.assertLogs("guihorizon.agent", level="WARNING"):
            doc = self.render("failed-skill")
        self.assertIn("Tap Continue", doc)
        self.assertIn("Skill check failed", doc)
        self.assertIn("<dt>Fallbacks</dt><dd>1</dd>", doc)
        self.assertIn("Goal verified", doc)

    def test_budget_exhaustion_does_not_claim_success(self):
        doc = self.render("normal", budget=1)
        self.assertIn("Step limit reached", doc)
        self.assertNotIn("Goal verified", doc)
        self.assertEqual(doc.count("<figure>"), 2)

    def test_private_no_overwrite_and_no_extra_payloads(self):
        image = Image.new("RGB", (24, 48), "white")
        payload = '<script>alert("private input")</script>'
        image.info["icc_profile"] = payload.encode()
        image.info["comment"] = str(self.path)
        frames = [(image, None, 0), (image, Action("type", text=payload), 1)]
        events = [
            RunEvent("execution", 1, 1, "model", "type", "executed"),
            RunEvent("termination", 1, 1, outcome="verified"),
        ]
        write_demo_report(self.path, frames, events)
        doc = self.path.read_text(encoding="utf-8")
        self.assertIn("default-src 'none'", doc)
        self.assertIn("script-src 'none'", doc)
        self.assertNotRegex(doc, r"(?i)<script|https?://|file:|private input")
        self.assertNotIn(str(self.path), doc)
        pngs = re.findall('src="data:image/png;base64,([^"]+)"', doc)
        self.assertEqual(len(pngs), 2)
        for png in pngs:
            with Image.open(io.BytesIO(base64.b64decode(png, validate=True))) as saved:
                self.assertEqual(saved.info, {})
                self.assertEqual(saved.tobytes(), image.tobytes())
        if os.name == "posix":
            self.assertEqual(self.path.stat().st_mode & 0o077, 0)
        with self.assertRaises(FileExistsError):
            write_demo_report(self.path, frames, events)
        self.assertEqual(self.path.read_text(encoding="utf-8"), doc)

    def test_mismatched_frames_do_not_create_a_partial_report(self):
        image = Image.new("RGB", (20, 40))
        first = (image, None, 0)
        tap = Action("tap", x=0.2, y=0.5)
        events = [RunEvent("execution", 1, 1, "skill", "tap", "skill_verified")]
        for frames in (
            [],
            [first],
            [first, (image, tap, 2)],
            [first, (image, None, 0)],
            [first, (image, Action("back"), 1)],
        ):
            with self.assertRaises(ValueError):
                write_demo_report(self.path, frames, events)
            self.assertFalse(self.path.exists())
