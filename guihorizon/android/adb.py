"""Single-device Android transport. The caller owns authorization and confirmation."""

from __future__ import annotations

import hashlib
import io
import math
import re
import shlex
import subprocess
import time
from typing import NamedTuple

from PIL import Image

from ..actions import Action


class AndroidError(RuntimeError):
    """An Android precondition failed or the result of an ADB operation is unknown."""


class InputRejectedError(AndroidError):
    """The device input was definitely not sent."""


class StaleScreenError(InputRejectedError):
    """The observation changed before dispatch. Capture a new screen and replan."""


class _Screen(NamedTuple):
    size: tuple[int, int]
    rotation: int | None
    pixel_digest: bytes


def _run(adb: str, *args: str, timeout: float) -> bytes:
    # Keep device output and command arguments (including typed text) out of errors.
    try:
        result = subprocess.run(
            [adb, *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise AndroidError("ADB timed out. Inspect the device before continuing.") from None
    except OSError:
        raise AndroidError("Cannot start ADB. Check the Platform-Tools installation.") from None
    if result.returncode:
        raise AndroidError("ADB failed. Check the connection and inspect the device.")
    return result.stdout


def pixel_index(value: float, extent: int) -> int:
    """Map either edge of the unit interval to a valid display pixel."""
    if not 0 <= value <= 1:
        raise InputRejectedError("Coordinate outside the display.")
    # Recover exact model-grid coordinates before flooring (0.175 * 720 < 126).
    # Keep the original sub-grid precision for arbitrary host coordinates.
    native = round(value * 1000)
    pixel = native * extent // 1000 if value == native / 1000 else int(value * extent)
    return min(pixel, extent - 1)


def _command(action: Action, width: int, height: int) -> list[str]:
    kind = action.kind
    if kind in {"tap", "swipe", "long_press"}:
        start = [str(pixel_index(action.x, width)), str(pixel_index(action.y, height))]
        if kind == "tap":
            return ["input", "tap", *start]
        end = start
        if kind == "swipe":
            end = [str(pixel_index(action.x2, width)), str(pixel_index(action.y2, height))]
        duration = str(max(1, round(action.duration * 1000)))
        return ["input", "swipe", *start, *end, duration]
    if kind == "type":
        return ["input", "text", action.text]
    if kind in {"back", "home"}:
        return ["input", "keyevent", f"KEYCODE_{kind.upper()}"]
    if kind == "launch":
        return [
            "am",
            "start",
            "-W",
            "-a",
            "android.intent.action.MAIN",
            "-c",
            "android.intent.category.LAUNCHER",
            "-p",
            action.text,
        ]
    raise InputRejectedError("Unsupported Android action.")


class AndroidDevice:
    """Pin one online ADB target and dispatch at most one input per observation."""

    @staticmethod
    def validate_action(action: Action) -> None:
        """Check ADB compatibility locally, without consuming an observation or doing I/O."""
        if not isinstance(action, Action):
            raise InputRejectedError("Expected a validated action.")
        # Action validates coordinates, durations and package names. Android's input
        # utility additionally rewrites the literal sequence %s to a space.
        if action.kind == "type" and (
            not re.fullmatch(r"[ -~]+", action.text) or "%s" in action.text
        ):
            raise InputRejectedError("ADB typing requires printable ASCII without literal %s.")

    @staticmethod
    def devices(adb: str = "adb", *, timeout: float = 15.0) -> list[str]:
        """Return authorized online serials, excluding offline and pending targets."""
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("ADB timeout must be positive and finite.")
        lines = _run(adb, "devices", timeout=timeout).decode(errors="replace").splitlines()
        return [
            fields[0]
            for line in lines
            if len(fields := line.split()) >= 2 and fields[1] == "device"
        ]

    def __init__(
        self, serial: str | None = None, *, adb: str = "adb", timeout: float = 15.0
    ) -> None:
        online = self.devices(adb, timeout=timeout)
        if serial is None:
            if len(online) != 1:
                raise AndroidError("Connect one authorized device or select an online serial.")
            serial = online[0]
        if serial not in online or serial.startswith("-"):
            raise AndroidError("The requested device is not online and authorized.")
        self.adb = adb
        self.serial = serial
        self.timeout = timeout
        self._frame: _Screen | None = None

    def _adb(self, *args: str) -> bytes:
        return _run(self.adb, "-s", self.serial, *args, timeout=self.timeout)

    def _rotation(self) -> int | None:
        # Keep only the orientation field on the host. Some Android builds omit it.
        result = self._adb("shell", "dumpsys input | grep -m 1 'SurfaceOrientation:' || :")
        match = re.search(rb"SurfaceOrientation:\s*([0-3])\b", result)
        return int(match[1]) if match else None

    def _capture(self) -> Image.Image:
        raw = self._adb("exec-out", "screencap", "-p")
        try:
            with Image.open(io.BytesIO(raw), formats=["PNG"]) as image:
                if image.width * image.height > 32_000_000:
                    raise AndroidError("Screen capture exceeds the supported pixel limit.")
                return image.convert("RGB")
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            raise AndroidError("ADB did not return a readable PNG screenshot.") from None

    def _observe(self) -> tuple[Image.Image, _Screen]:
        rotation = self._rotation()
        frame = self._capture()
        # Bind the decoded RGB pixels, independent of PNG encoding and caller edits.
        return frame, _Screen(frame.size, rotation, hashlib.sha256(frame.tobytes()).digest())

    @property
    def observation_rotation(self) -> int | None:
        """Read the pending screenshot's rotation without I/O, or None if unavailable."""
        return self._frame.rotation if self._frame is not None else None

    def screenshot(self) -> Image.Image:
        """Capture the default display and bind one input to the observed screen."""
        self._frame = None
        frame, self._frame = self._observe()
        return frame

    def execute(self, action: Action, *, expected_size: tuple[int, int]) -> None:
        """Execute a confirmed action once. Never automatically replay a failed input."""
        previous, self._frame = self._frame, None
        self.validate_action(action)
        if action.kind == "stop":
            return
        if action.kind == "wait":
            time.sleep(action.duration)
            return

        if previous is None:
            raise InputRejectedError("Take a fresh screenshot before executing this action.")
        if previous.size != expected_size:
            raise StaleScreenError("Unexpected display size. Capture a new screen and replan.")
        command = _command(action, *expected_size)
        try:
            _, current = self._observe()
        except AndroidError as exc:
            raise InputRejectedError("Could not verify the screen before input.") from exc
        if current != previous:
            raise StaleScreenError("Screen changed. Capture a new screen and replan.")

        # ADB sends shell arguments to the Android shell as one command string.
        output = self._adb("shell", shlex.join(command))
        if action.kind == "launch" and not re.search(rb"(?m)^Status:\s*ok\s*$", output):
            raise AndroidError("Could not confirm app launch. Inspect the current screen.")
