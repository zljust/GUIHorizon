"""Single-device Android transport. The caller owns authorization and confirmation."""

from __future__ import annotations

import io
import math
import re
import shlex
import subprocess
import time

from PIL import Image

from ..actions import Action


class AndroidError(RuntimeError):
    """An Android precondition failed or the result of an ADB operation is unknown."""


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


def _pixel(value: float, extent: int) -> int:
    """Map either edge of the unit interval to a valid display pixel."""
    if not 0 <= value <= 1:
        raise AndroidError("Coordinate outside the display.")
    return min(int(value * extent), extent - 1)


def _command(action: Action, width: int, height: int) -> list[str]:
    kind = action.kind
    if kind in {"tap", "swipe", "long_press"}:
        start = [str(_pixel(action.x, width)), str(_pixel(action.y, height))]
        if kind == "tap":
            return ["input", "tap", *start]
        end = start
        if kind == "swipe":
            end = [str(_pixel(action.x2, width)), str(_pixel(action.y2, height))]
        duration = str(max(1, round(action.duration * 1000)))
        return ["input", "swipe", *start, *end, duration]
    if kind == "type":
        # Android's input utility rewrites the literal sequence %s to a space.
        if not re.fullmatch(r"[ -~]+", action.text) or "%s" in action.text:
            raise AndroidError("ADB typing requires printable ASCII without literal %s.")
        return ["input", "text", action.text]
    if kind in {"back", "home"}:
        return ["input", "keyevent", f"KEYCODE_{kind.upper()}"]
    if kind == "launch":
        if not re.fullmatch(r"[A-Za-z]\w*(?:\.[A-Za-z]\w*)+", action.text, re.ASCII):
            raise AndroidError("Invalid Android package name.")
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
    raise AndroidError("Unsupported Android action.")


class AndroidDevice:
    """Pin one online ADB target and dispatch at most one input per observation."""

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
        self._frame: tuple[tuple[int, int], int | None] | None = None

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

    def screenshot(self) -> Image.Image:
        """Capture the default display at its current resolution and remember its geometry."""
        self._frame = None
        rotation = self._rotation()
        frame = self._capture()
        self._frame = (frame.size, rotation)
        return frame

    def execute(self, action: Action, *, expected_size: tuple[int, int]) -> None:
        """Execute a confirmed action once. Never automatically replay a failed input."""
        if action.kind == "stop":
            self._frame = None
            return
        if action.kind == "wait":
            self._frame = None
            time.sleep(action.duration)
            return

        previous, self._frame = self._frame, None
        if previous is None or previous[0] != expected_size:
            raise AndroidError("Take a fresh screenshot before executing this action.")
        command = _command(action, *expected_size)
        if self._capture().size != expected_size or (
            previous[1] is not None and self._rotation() != previous[1]
        ):
            raise AndroidError("Display geometry changed. Capture a new screen and replan.")

        # ADB sends shell arguments to the Android shell as one command string.
        output = self._adb("shell", shlex.join(command))
        if action.kind == "launch" and not re.search(rb"(?m)^Status:\s*ok\s*$", output):
            raise AndroidError("Could not confirm app launch. Inspect the current screen.")
