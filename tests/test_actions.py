"""Action schema and the boundary between model and host instructions."""

import json
import unittest

from guihorizon import Action, parse_action


class ActionTests(unittest.TestCase):
    def test_native_history(self):
        for item in (
            {"action": "CLICK", "touch_coord": [0, 1000]},
            {"action": "SWIPE", "touch_coord": [500, 800], "lift_coord": [510, 100]},
            {"action": "LONG_PRESS", "touch_coord": [327, 639]},
            {"action": "TYPE", "text": "示例"},
            {"action": "KEY_BACK"},
            {"action": "KEY_HOME"},
            {"action": "WAIT"},
            {"action": "STOP"},
        ):
            with self.subTest(item=item):
                self.assertEqual(parse_action(json.dumps(item)).to_history(), item)
        self.assertEqual(parse_action('{"action":"STOP","status":"success"}'), Action("stop"))
        self.assertEqual(Action("tap", x=0, y=1).to_history()["touch_coord"], [0, 1000])

    def test_invalid_coordinates(self):
        for xy in [[False, 1], [10], [1, 2, 3], "12", [0, -1], [1001, 0], [1, float("nan")]]:
            with self.subTest(xy=xy), self.assertRaises(ValueError):
                parse_action(json.dumps({"action": "CLICK", "touch_coord": xy}))

    def test_reject_ambiguous_or_cross_type_payloads(self):
        for raw in [
            "[]",
            "null",
            '{"action":"STOP","status":"failed"}',
            '{"action":"TYPE","text":""}',
            '{"action":"KEY_BACK","action":"STOP"}',
            '{"action":"KEY_BACK"}{}',
            '{"action":"LAUNCH","text":"org.example.app"}',
            '{"action":"SWIPE","touch_coord":[0,1]}',
            '{"action":"WAIT","text":"unexpected"}',
            '{"action":"TYPE","text":1}',
            '{"action":"CLICK","touch_coord":[20,20],"lift_coord":[1,2]}',
        ]:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                parse_action(raw)

    def test_programmatic_actions(self):
        for args in [
            {"kind": "tap"},
            {"kind": "swipe", "x": 0, "y": 1},
            {"kind": "home", "text": "test"},
            {"kind": "wait", "duration": float("inf")},
            {"kind": "type", "text": "a\x00b"},
            {"kind": "wait", "duration": -1},
            {"kind": "launch", "text": "package name"},
            {"kind": "tap", "x": True, "y": 0},
        ]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                Action(**args)
