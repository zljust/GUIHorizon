"""Offline Settings task. All artwork, interactions and faults are synthetic."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFont

from .actions import Action
from .agent import GUIHorizon, RunResult
from .skills import Observation, Skill
from .telemetry import RunEvent

PROMPT = "Open Display, turn on dark theme, then return to Settings."
SCENARIOS = ("normal", "stale", "failed-skill")
FrameCallback = Callable[[Image.Image, Action | None, int], None]
_SIZE = (360, 640)
# Visible affordances used by the pixel policy, including the switch's two states.
_DISPLAY, _OFF, _ON, _BACK, _CONTINUE = "#7655ce", "#919bad", "#159575", "#3368bd", "#13655d"


@lru_cache(maxsize=12)
def _font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow 10.0 has only the fixed-size default font.
        return ImageFont.load_default()


class SettingsDevice:
    """A small tap-driven environment. Only the task evaluator reads its state."""

    serial = "synthetic-settings"

    def __init__(self, *, show_tip: bool = False, on_frame: FrameCallback | None = None):
        self.page = "settings"
        self.dark_theme = False
        self._show_tip = show_tip
        self._reordered = False
        self._on_frame = on_frame
        self._executed = 0
        self._emit(None)

    def _emit(self, action: Action | None) -> None:
        if self._on_frame:
            self._on_frame(self.screenshot(), action, self._executed)

    def reorder(self) -> None:
        """Simulate a live refresh swapping the Display and Sound rows."""
        self._reordered = not self._reordered
        self._emit(None)

    def _rows(self) -> list[tuple[str, str, str]]:
        rows = [
            ("Wi-Fi", "Connected", "#287bb4"),
            ("Display", "Dark theme" if self.dark_theme else "Light theme", _DISPLAY),
            ("Sound", "Ring and notification volume", "#c46442"),
            ("Battery", "84% available", "#27816f"),
            ("Privacy", "Permissions and controls", "#516880"),
        ]
        if self._reordered:
            rows[1], rows[2] = rows[2], rows[1]
        return rows

    def screenshot(self) -> Image.Image:
        dark = self.dark_theme
        bg, surface, ink, muted, line = (
            ("#111c25", "#1d2c37", "#f4f9fc", "#b2c4ce", "#334957")
            if dark
            else ("#eff3f6", "#ffffff", "#182939", "#576b7d", "#e1e9ee")
        )
        image = Image.new("RGB", _SIZE, bg)
        draw = ImageDraw.Draw(image)

        def label(x, y, text, size, color=ink, anchor="lm"):
            draw.text((x, y), text, font=_font(size), fill=color, anchor=anchor)

        box = draw.rounded_rectangle
        label(24, 24, "9:41", 14)
        box((308, 18, 333, 30), 4, outline=ink, width=2)
        box((311, 21, 328, 27), 2, fill=ink)
        draw.line((335, 22, 335, 26), fill=ink, width=2)
        box((125, 620, 235, 624), 2, fill=muted)
        if self.page == "settings":
            label(24, 87, "Settings", 36)
            label(25, 133, "DEVICE PREFERENCES", 12, muted)
            box((18, 157, 342, 557), 23, fill=surface)
            for i, (name, subtitle, color) in enumerate(self._rows()):
                y = 197 + i * 80
                if i:
                    draw.line((86, y - 40, 325, y - 40), fill=line)
                box((34, y - 19, 72, y + 19), 13, fill=color)
                if name == "Display":
                    draw.ellipse((45, y - 7, 61, y + 5), outline="white", width=2)
                    draw.line((49, y + 9, 57, y + 9), fill="white", width=2)
                elif name == "Wi-Fi":
                    for r in (5, 9, 13):
                        draw.arc((53 - r, y + 6 - r, 53 + r, y + 6 + r), 219, 321, "white", 2)
                    draw.ellipse((52, y + 5, 54, y + 7), fill="white")
                elif name == "Sound":
                    for x, h in ((46, 4), (51, 8), (56, 6), (61, 3)):
                        draw.line((x, y - h, x, y + h), "white", 2)
                elif name == "Battery":
                    box((43, y - 6, 61, y + 6), 3, outline="white", width=2)
                    draw.line((64, y - 2, 64, y + 2), "white", 2)
                else:
                    draw.arc((48, y - 10, 58, y + 3), 180, 360, "white", 2)
                    box((45, y - 3, 61, y + 8), 3, outline="white", width=2)
                label(89, y - 11, name, 19)
                label(89, y + 13, subtitle, 14, muted)
                draw.line((313, y - 6, 319, y, 313, y + 6), fill=muted, width=2)
            return image

        label(24, 130, "Display", 36)
        # The illustration reflects the current theme. It is decorative, never a target.
        sky = "#354371" if dark else "#a3dbe0"
        box((18, 178, 342, 358), 23, fill=sky)
        draw.ellipse((222, 199, 281, 258), fill="#ffedbb")
        if dark:
            draw.ellipse((211, 191, 261, 241), fill=sky)
        draw.polygon(
            [(18, 301), (99, 221), (206, 315), (342, 258), (342, 332), (18, 332)],
            fill="#647ca3" if dark else "#679da1",
        )
        box((18, 303, 342, 358), 23, fill="#315062" if dark else "#316b6c")
        draw.polygon(
            [(18, 331), (18, 268), (101, 302), (219, 270), (342, 303), (342, 332)],
            fill="#315062" if dark else "#316b6c",
        )
        label(39, 331, "Dark theme" if dark else "Light theme", 17, "white")
        if self.page == "tip":
            label(25, 410, "Choose your theme", 24)
            label(25, 450, "Your choice applies to all Settings pages.", 15, muted)
            box((24, 492, 336, 550), 22, fill=_CONTINUE)
            label(180, 521, "Continue", 18, "white", "mm")
        else:
            box((21, 54, 65, 98), 16, fill=_BACK)
            draw.line((47, 67, 38, 76, 47, 85), fill="white", width=3)
            box((18, 388, 342, 477), 21, fill=surface)
            label(37, 420, "Dark theme", 20)
            label(37, 447, "On" if dark else "Off", 15, muted)
            box((264, 415, 321, 449), 17, fill=_ON if dark else _OFF)
            x = 304 if dark else 281
            draw.ellipse((x - 12, 420, x + 12, 444), fill="white")
            label(27, 514, "Changes apply immediately.", 15, muted)
        return image

    def execute(self, action: Action, *, expected_size: tuple[int, int]) -> None:
        """Hit-test in screen coordinates. Blank space and unrelated rows are inert."""
        if expected_size != _SIZE or action.kind != "tap":
            raise ValueError("Expected a tap on the current synthetic screen.")
        x, y = round(action.x * (_SIZE[0] - 1)), round(action.y * (_SIZE[1] - 1))
        if self.page == "settings":
            row = (y - 157) // 80
            if 18 <= x <= 342 and 0 <= row < 5 and self._rows()[row][0] == "Display":
                self.page = "tip" if self._show_tip else "display"
        elif self.page == "tip":
            if 24 <= x <= 336 and 492 <= y <= 550:
                self.page = "display"
                self._show_tip = False
        elif 21 <= x <= 65 and 54 <= y <= 98:
            self.page = "settings"
        elif 264 <= x <= 321 and 415 <= y <= 449:
            self.dark_theme = not self.dark_theme
        self._executed += 1
        self._emit(action)


def goal_reached(device: SettingsDevice) -> bool:
    """Grade the persisted preference and the final page independently of the policy."""
    return device.dark_theme and device.page == "settings"


def _locate(screen: Image.Image, color: str) -> dict[str, float] | None:
    """Locate a visible control by fill, rejecting absent or widely repeated colors."""
    if screen.mode != "RGB":
        return None
    r, g, b = ImageChops.difference(screen, Image.new("RGB", screen.size, color)).split()
    mask = ImageChops.lighter(r, ImageChops.lighter(g, b)).point([255] + [0] * 255)
    bounds = mask.getbbox()
    if not bounds:
        return None
    left, top, right, bottom = bounds
    # A second copy of a control expands the box. Never tap between two matches.
    expected = {_DISPLAY: (39, 39), _BACK: (45, 45), _CONTINUE: (313, 59)}
    if (right - left, bottom - top) != expected.get(color, (58, 35)):
        return None
    return {"x": (left + right) / (2 * screen.width), "y": (top + bottom) / (2 * screen.height)}


def _control_skill(name: str, target: str, effect: str) -> Skill:
    def match(view: Observation) -> dict | None:
        return _locate(view.screen, target) if view.instruction == PROMPT else None

    return Skill(
        name,
        match,
        lambda binding: Action("tap", **binding),
        lambda before, after, binding: _locate(after.screen, effect) is not None,
    )


class PixelPolicy:
    """A deterministic screenshot rule for this one task. No model or device access."""

    def __init__(self):
        self.calls = 0

    def predict_raw(
        self, screenshot: str | Path | Image.Image, instruction: str, history: list[dict[str, Any]]
    ) -> str:
        self.calls += 1
        if isinstance(screenshot, Image.Image) and instruction == PROMPT:
            for color in (_CONTINUE, _OFF, _DISPLAY, _BACK):
                tap = _locate(screenshot, color)
                if tap:
                    return json.dumps(Action("tap", **tap).to_history())
        return json.dumps({"action": "STOP"})


@dataclass(frozen=True)
class DemoResult:
    result: RunResult
    page: str
    dark_theme: bool
    predictor_calls: int
    approvals: int


def run_demo(
    scenario: str = "normal",
    *,
    trace_path: str | Path | None = None,
    max_steps: int = 8,
    on_event: Callable[[RunEvent], None] | None = None,
    on_frame: FrameCallback | None = None,
) -> DemoResult:
    """Run against a fresh synthetic device, with no route to a live device.

    on_frame receives (independent RGB image, action, executed count). The initial
    screen and the stale scenario's layout refresh both have action=None.
    """
    if scenario not in SCENARIOS:
        raise ValueError(f"Choose a scenario from {SCENARIOS}.")
    device = SettingsDevice(show_tip=scenario == "failed-skill", on_frame=on_frame)
    policy = PixelPolicy()
    approvals = 0

    def review(action: Action, view: Observation) -> bool:
        nonlocal approvals
        if action.kind != "tap" or view.instruction != PROMPT:
            return False
        approvals += 1
        if scenario == "stale" and approvals == 1:
            device.reorder()
        return True

    skills = (
        _control_skill("open-display", _DISPLAY, _OFF),
        _control_skill("enable-dark-theme", _OFF, _ON),
    )
    result = GUIHorizon(policy, skills=skills).run(
        PROMPT,
        device=device,
        dry_run=False,
        confirm=review,
        goal=lambda _: goal_reached(device),
        max_steps=max_steps,
        settle_seconds=0,
        trace_path=trace_path,
        on_event=on_event,
    )
    return DemoResult(result, device.page, device.dark_theme, policy.calls, approvals)
