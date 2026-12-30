"""Conservative visual features for flat, opaque UI screenshots.

The extractors abstain on unsupported frames. A match says nothing about an
icon's semantics or whether it is safe to tap. No image is retained.
"""

from __future__ import annotations

import hashlib
import struct
from collections import Counter

from PIL import Image, ImageChops, ImageOps


def _rgb(screen: Image.Image) -> Image.Image | None:
    if not isinstance(screen, Image.Image):
        return None
    w, h = screen.size
    if min(w, h) < 32 or max(w, h) > 4096 or w * h > 5_000_000:
        return None
    if screen.mode == "RGB":
        return screen
    if screen.mode == "RGBA" and screen.getchannel("A").getextrema() == (255, 255):
        return screen.convert("RGB")
    return None


def signature(screen: Image.Image) -> str:
    """Hash the palette and local contrast, ignoring the order of separate rows.

    Return an empty string on blank, noisy or unsupported frames. Exact counts
    intentionally invalidate matches when the pixels of a control change.
    """
    image = _rgb(screen)
    if image is None:
        return ""
    digest = hashlib.sha256(b"page-v1" + struct.pack(">II", *image.size))
    digest.update(struct.pack(">768I", *image.histogram()))
    edges = 0
    for dx, dy in ((1, 0), (0, 1)):
        diff = ImageChops.difference(image, ImageChops.offset(image, dx, dy)).histogram()
        # Require predominantly flat surfaces and some visible boundaries.
        if sum(diff[::256]) < 2 * image.width * image.height:
            return ""
        edges += sum(sum(diff[i + 16 : i + 256]) for i in (0, 256, 512))
        digest.update(struct.pack(">768I", *diff))
    return digest.hexdigest() if edges >= 32 else ""


def _components(mask: Image.Image):
    """Four-connected components. The one-pixel border prevents row wraparound."""
    stride = mask.width + 2
    data = bytearray(ImageOps.expand(mask, 1).tobytes())
    pos = 0
    while (pos := data.find(b"\xff", pos)) != -1:
        data[pos] = 0
        pending = [pos]
        top, left = divmod(pos, stride)
        right, bottom, area = left, top, 0
        while pending:
            i = pending.pop()
            y, x = divmod(i, stride)
            left, right = min(left, x), max(right, x)
            bottom = max(bottom, y)
            area += 1
            for j in (i - 1, i + 1, i - stride, i + stride):
                if data[j]:
                    data[j] = 0
                    pending.append(j)
        yield (left - 1, top - 1, right, bottom), area


def controls(screen: Image.Image) -> dict[str, tuple[int, int, int, int]]:
    """Bind unique icons to nearby row content, including labels on either side.

    An intact row can move. A changed label or scale invalidates the binding.
    Reject duplicate icons before considering context, even if their labels differ.
    """
    image = _rgb(screen)
    if image is None or not signature(image):
        return {}
    colors = image.getcolors(16384)
    if not colors:
        return {}
    w, h = image.size
    side = max(7, min(w, h) // 80)
    minimum = side * side // 2
    fills = [(n, c) for n, c in colors if minimum <= n <= w * h // 8 and max(c) - min(c) >= 24]
    # Never inspect only a prefix of a crowded screen. It might hide duplicates.
    if len(fills) > 24 or sum(n for n, _ in fills) > 300_000:
        return {}
    channels = image.split()
    candidates = []
    for _, color in fills:
        mask = None
        for channel, value in zip(channels, color, strict=True):
            lut = [0] * 256
            lut[value] = 255
            part = channel.point(lut)
            mask = part if mask is None else ImageChops.multiply(mask, part)
        for box, area in _components(mask):
            left, top, right, bottom = box
            a, b = right - left, bottom - top
            if (
                min(a, b) < side
                or max(a, b) > min(w, h) // 3
                or max(a, b) > 2 * min(a, b)
                or 2 * area < a * b
            ):
                continue
            key = hashlib.sha256(
                b"icon-v1" + bytes(color) + struct.pack(">II", a, b) + mask.crop(box).tobytes()
            ).hexdigest()
            candidates.append((key, box))
            if len(candidates) > 128:
                return {}

    counts = Counter(k for k, _ in candidates)
    matches = {}
    for key, (left, top, right, bottom) in candidates:
        # A cutout inside a glyph may form a second island of its fill color.
        if left == 0 or top == 0 or right == w or bottom == h:
            continue
        if counts[key] != 1 or any(
            other != key and x <= left and y <= top and r >= right and b >= bottom
            for other, (x, y, r, b) in candidates
        ):
            continue
        # Align the row patch to the icon, padding clipped margins with its
        # surroundings. A palette-preserving label swap must break this binding.
        wide, high = right - left, bottom - top
        margin, pad = min(w, 8 * max(wide, high)), high // 4
        row = Image.new("RGB", (wide + 2 * margin, high + 2 * pad), image.getpixel((left - 1, top)))
        row.paste(image, (margin - left, pad - top))
        bound = hashlib.sha256(b"row-v1" + bytes.fromhex(key) + row.tobytes()).hexdigest()
        matches[bound] = (left, top, right, bottom)
    return matches


def anchors(screen: Image.Image) -> dict[str, tuple[float, float]]:
    """Normalized icon centers for inspection. The executor binds within the box."""
    w, h = screen.size
    return {
        key: ((left + right - 1) / (2 * (w - 1)), (top + bottom - 1) / (2 * (h - 1)))
        for key, (left, top, right, bottom) in controls(screen).items()
    }
