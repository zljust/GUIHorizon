"""ADB transport tests. No connected device, server, or Android SDK is required."""

import io
import json
import os
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from guihorizon.actions import Action
from guihorizon.android import AndroidDevice, AndroidError


def png(size=(100, 200)):
    buf = io.BytesIO()
    Image.new("RGBA", size, (80, 120, 90, 255)).save(buf, "PNG")
    return buf.getvalue()


class AndroidTests(unittest.TestCase):
    def setUp(self):
        self.targets = (
            b"List of devices attached\nprimary\tdevice\nsecond\toffline\nother\tunauthorized\n"
        )
        self.capture = png()
        self.rotation = b"SurfaceOrientation: 0\n"
        self.commands = []
        self.launch = b"Status: ok\n"
        mock = patch("guihorizon.android.adb.subprocess.run", side_effect=self.adb)
        self.run = mock.start()
        self.addCleanup(mock.stop)

    def adb(self, args, **kwargs):
        self.assertFalse(kwargs.get("shell"))
        self.assertGreater(kwargs["timeout"], 0)
        if args[1:] == ["devices"]:
            payload = self.targets
        else:
            self.assertEqual(args[1:3], ["-s", "primary"])
            if args[3:] == ["exec-out", "screencap", "-p"]:
                payload = self.capture
            else:
                self.assertEqual(args[3], "shell")
                if args[4].startswith("dumpsys input"):
                    payload = self.rotation
                else:
                    self.commands.append(shlex.split(args[4]))
                    payload = self.launch if self.commands[-1][0] == "am" else b""
        return subprocess.CompletedProcess(args, 0, stdout=payload, stderr=b"")

    def test_online_only_and_explicit_selection(self):
        self.assertEqual(AndroidDevice.devices(), ["primary"])
        self.assertEqual(AndroidDevice().serial, "primary")
        self.targets += b"another\tdevice\n"
        with self.assertRaises(AndroidError):
            AndroidDevice()
        self.assertEqual(AndroidDevice("primary").serial, "primary")
        with self.assertRaises(AndroidError):
            AndroidDevice("other")
        self.targets = b""
        with self.assertRaises(AndroidError):
            AndroidDevice()

    def test_display_coordinates_and_gestures(self):
        device = AndroidDevice()
        self.capture = png((300, 100))
        for action, expected in [
            (Action("tap", x=1.0, y=0.0), ["tap", "299", "0"]),
            (
                Action("long_press", x=0.2, y=0.4, duration=0.8),
                ["swipe", "60", "40", "60", "40", "800"],
            ),
            (
                Action("swipe", x=0.5, y=1.0, x2=0, y2=0.1, duration=0.3),
                ["swipe", "150", "99", "0", "10", "300"],
            ),
            (Action("back"), ["keyevent", "KEYCODE_BACK"]),
            (Action("home"), ["keyevent", "KEYCODE_HOME"]),
        ]:
            with self.subTest(action=action.kind):
                frame = device.screenshot()
                self.assertEqual((frame.mode, frame.size), ("RGB", (300, 100)))
                device.execute(action, expected_size=frame.size)
                self.assertEqual(self.commands[-1], ["input", *expected])

    def test_refuse_stale_frame_or_changed_geometry(self):
        device = AndroidDevice()
        original = device.screenshot()
        with self.assertRaises(AndroidError):
            device.execute(Action("back"), expected_size=(10, 20))
        with self.assertRaises(AndroidError):
            device.execute(Action("back"), expected_size=original.size)
        device.screenshot()
        self.rotation = b"SurfaceOrientation: 2"
        with self.assertRaises(AndroidError):
            device.execute(Action("home"), expected_size=original.size)
        self.rotation = b""
        device.screenshot()
        self.capture = png((200, 100))
        with self.assertRaises(AndroidError):
            device.execute(Action("tap", x=0.2, y=0.4), expected_size=original.size)
        self.assertEqual(self.commands, [])

    def test_unsupported_typing_is_never_dispatched(self):
        device = AndroidDevice()
        for text in ("你好", "literal%s"):
            with self.subTest(text=text):
                frame = device.screenshot()
                with self.assertRaises(AndroidError):
                    device.execute(Action("type", text=text), expected_size=frame.size)
        self.assertEqual(self.commands, [])

    def test_launch_package_and_detect_unsuccessful_start(self):
        device = AndroidDevice()
        action = Action("launch", text="org.example.demo")
        device.execute(action, expected_size=device.screenshot().size)
        self.assertEqual(self.commands[-1][-2:], ["-p", "org.example.demo"])
        self.launch = b"Error: unable to resolve Intent"
        with self.assertRaises(AndroidError):
            device.execute(action, expected_size=device.screenshot().size)
        self.assertEqual(len(self.commands), 2)

    def test_wait_and_stop_are_local(self):
        device = AndroidDevice()
        self.run.reset_mock()
        with patch("guihorizon.android.adb.time.sleep") as sleep:
            device.execute(Action("wait", duration=0.5), expected_size=(100, 200))
            device.execute(Action("stop"), expected_size=(100, 200))
            sleep.assert_called_once_with(0.5)
        self.run.assert_not_called()

    def test_timeout_consumes_the_approval_without_retry(self):
        device = AndroidDevice()
        frame = device.screenshot()
        action = Action("type", text="test note")

        def timeout(args, **kwargs):
            if args[-1].startswith("input text"):
                self.commands.append(args[-1])
                raise subprocess.TimeoutExpired(args, 1)
            return self.adb(args, **kwargs)

        self.run.side_effect = timeout
        with self.assertRaises(AndroidError) as error:
            device.execute(action, expected_size=frame.size)
        self.assertNotIn(action.text, str(error.exception))
        with self.assertRaises(AndroidError):
            device.execute(action, expected_size=frame.size)
        self.assertEqual(len(self.commands), 1)

    def test_invalid_capture_and_sanitized_failures(self):
        device = AndroidDevice()
        self.capture = b"capture denied"
        with self.assertRaises(AndroidError):
            device.screenshot()
        for problem in (FileNotFoundError("private"), subprocess.TimeoutExpired("private", 1)):
            self.run.side_effect = problem
            with self.assertRaises(AndroidError) as error:
                device.screenshot()
            self.assertNotIn("private", str(error.exception))
        self.run.side_effect = None
        self.run.return_value = subprocess.CompletedProcess([], 1, b"", b"private")
        with self.assertRaises(AndroidError) as error:
            device.screenshot()
        self.assertNotIn("private", str(error.exception))


@unittest.skipUnless(os.name == "posix", "uses a temporary executable")
class SubprocessContractTests(unittest.TestCase):
    def test_text_remains_one_remote_argument(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "frame.png").write_bytes(png())
            adb = root / "fake adb"
            adb.write_text(
                """#!/usr/bin/env python3
import json
from pathlib import Path
import sys

root = Path(__file__).parent
args = sys.argv[1:]
if args == ["devices"]:
    print("primary device")
elif args == ["-s", "primary", "exec-out", "screencap", "-p"]:
    sys.stdout.buffer.write((root / "frame.png").read_bytes())
elif args[:3] == ["-s", "primary", "shell"] and len(args) == 4:
    if not args[3].startswith("dumpsys input"):
        (root / "command.json").write_text(json.dumps(args[3]))
else:
    sys.exit(1)
""",
                encoding="utf-8",
            )
            adb.chmod(0o700)
            device = AndroidDevice(adb=str(adb))
            text = "person's note && $HOME | (hello); `demo`"
            device.execute(Action("type", text=text), expected_size=device.screenshot().size)
            command = json.loads((root / "command.json").read_text())
            self.assertEqual(shlex.split(command), ["input", "text", text])
