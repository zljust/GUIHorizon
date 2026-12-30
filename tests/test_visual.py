import random
import unittest

from PIL import Image, ImageDraw

from guihorizon import Action, Observation, SkillMemory
from guihorizon.sandbox import SettingsDevice
from guihorizon.visual import anchors, signature


class VisualTests(unittest.TestCase):
    def test_settings_icon_relocates_and_screen_transitions_change_signature(self):
        device = SettingsDevice(show_tip=True)
        home = device.screenshot()
        before = anchors(home)
        display = [
            k for k, (x, y) in before.items() if abs(x * 359 - 53) < 2 and abs(y * 639 - 277) < 2
        ]
        self.assertEqual(len(display), 1)
        self.assertRegex(display[0], r"^[0-9a-f]{64}$")
        device.reorder()
        moved = device.screenshot()
        self.assertEqual(signature(home), signature(moved))
        x, y = anchors(moved)[display[0]]
        self.assertAlmostEqual(x * 359, 53)
        self.assertAlmostEqual(y * 639, 357)
        device.execute(Action("tap", x=x, y=y), expected_size=moved.size)
        tip = device.screenshot()
        device.execute(Action("tap", x=0.5, y=0.8), expected_size=tip.size)
        settings = device.screenshot()
        signatures = {signature(frame) for frame in (home, tip, settings)}
        self.assertNotIn("", signatures)
        self.assertEqual(len(signatures), 3)

    def test_repeated_icons_abstain_without_hiding_a_different_glyph(self):
        frame = Image.new("RGB", (240, 240), "white")
        draw = ImageDraw.Draw(frame)

        def icon(x, y, bar=False):
            draw.rectangle((x, y, x + 20, y + 20), fill="#924917")
            if bar:
                draw.line((x + 4, y + 10, x + 16, y + 10), width=3, fill="white")

        icon(12, 110)
        baseline = anchors(frame)
        self.assertEqual(len(baseline), 1)
        icon(45, 110, bar=True)
        distinct = anchors(frame)
        self.assertEqual(len(distinct), 2)
        for x, y in ((0, 30), (87, 110), (120, 110)):
            icon(x, y)
            # The neighbor changed, so check which glyph survived by its center.
            self.assertEqual(list(anchors(frame).values()), [(55 / 239, 120 / 239)])
        self.assertEqual(signature(frame), signature(frame.copy()))

    def test_reuse_requires_an_intact_icon_and_label_pair(self):
        def page(rows):
            frame = Image.new("RGB", (240, 180), "white")
            draw = ImageDraw.Draw(frame)
            for y, (color, label) in zip((40, 120), rows, strict=True):
                draw.rectangle((28, y - 12, 52, y + 12), fill=color)
                draw.text((68, y - 6), label, fill="black")
            return Observation("Select OK", frame, (), 1)

        home = page([("blue", "OK"), ("red", "CANCEL")])
        shuffled = page([("red", "CANCEL"), ("blue", "OK")])
        relabelled = page([("blue", "CANCEL"), ("red", "OK")])
        # The page histogram alone cannot tell which text belongs to which icon.
        self.assertEqual(signature(home.screen), signature(relabelled.screen))
        self.assertTrue(anchors(home.screen).keys().isdisjoint(anchors(relabelled.screen)))
        memory = SkillMemory(scope="label-test")
        after = Observation("Select OK", SettingsDevice().screenshot(), (), 1)
        for _ in range(2):
            episode = memory.begin()
            episode.record(home, Action("tap", x=40 / 239, y=40 / 179), after)
            episode.commit()
        skill = memory.begin().skill
        self.assertEqual(int(skill.match(shuffled)["y"] * 180), 120)
        self.assertIsNone(skill.match(relabelled))

    def test_translation_and_opaque_alpha(self):
        patch = Image.new("RGB", (33, 33), "#ff4589")
        left = Image.new("RGB", (200, 200), "white")
        right = left.copy()
        left.paste(patch, (20, 40))
        right.paste(patch, (110, 120))
        self.assertEqual(signature(left), signature(right))
        self.assertEqual(anchors(left).keys(), anchors(right).keys())
        self.assertNotEqual(anchors(left), anchors(right))
        self.assertEqual(anchors(left), anchors(left.convert("RGBA")))
        self.assertEqual(signature(left), signature(left.convert("RGBA")))

    def test_unsupported_frames_abstain(self):
        noise = Image.frombytes("RGB", (80, 80), random.Random(10).randbytes(80 * 80 * 3))
        for frame in (
            Image.new("RGB", (160, 160), "red"),
            Image.new("RGBA", (160, 160)),
            Image.new("RGB", (4097, 50)),
            Image.new("RGB", (0, 0)),
            noise,
        ):
            with self.subTest(size=frame.size, mode=frame.mode):
                self.assertEqual(signature(frame), "")
                self.assertEqual(anchors(frame), {})


if __name__ == "__main__":
    unittest.main()
