"""Text overlays with macros: "{DX_CALL} DE {MY_CALL}" drawn over a picture.

Text gets a dark outline so it stays readable over any photo.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

# Presets: name -> (top line, bottom line). The user can edit each one.
PRESETS: dict[str, tuple[str, str]] = {
    "CQ": ("CQ CQ DE {MY_CALL}", "{MY_GRID}"),
    "Reply": ("{DX_CALL} DE {MY_CALL}", "UR {RST_SENT} {MY_GRID}"),
    "73": ("{DX_CALL} TNX QSO", "73 DE {MY_CALL}"),
}

MACROS = ["MY_CALL", "MY_GRID", "DX_CALL", "DX_NAME", "DX_QTH", "DX_GRID",
          "RST_SENT", "RST_RCVD", "FREQ", "BAND", "MODE", "UTC", "DATE"]

_MACRO_RE = re.compile(r"\{([A-Z_]+)\}")

BOLD_FONTS = [
    "arialbd.ttf",                                            # Windows
    "C:/Windows/Fonts/arialbd.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",      # macOS
    "/Library/Fonts/Arial Bold.ttf",
    "DejaVuSans-Bold.ttf",                                    # Linux
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]


def expand(template: str, values: dict[str, str]) -> str:
    """Fill in {MACROS}. Unknown or empty macros become empty; spacing is tidied."""
    now = datetime.now(timezone.utc)
    vals = {"UTC": now.strftime("%H:%MZ"), "DATE": now.strftime("%Y-%m-%d")}
    vals.update({k: v for k, v in values.items() if v is not None})
    text = _MACRO_RE.sub(lambda m: str(vals.get(m.group(1), "")), template)
    return " ".join(text.split())


@lru_cache(maxsize=32)
def _font(size: int) -> ImageFont.FreeTypeFont:
    for name in BOLD_FONTS:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def _fitted_font(draw, text: str, max_w: int, size: int):
    while size > 8:
        f = _font(size)
        x0, _, x1, _ = draw.textbbox((0, 0), text, font=f, stroke_width=max(1, size // 12))
        if x1 - x0 <= max_w:
            return f
        size -= 1
    return _font(8)


def render(img: Image.Image, top: str, bottom: str) -> Image.Image:
    """Draw an (already expanded) top and bottom line centred over a copy of img."""
    out = img.convert("RGB").copy()
    d = ImageDraw.Draw(out)
    w, h = out.size
    size = max(10, h // 9)                       # 28 px on a 256-line picture
    margin = max(4, w // 40)
    for text, at_top in ((top, True), (bottom, False)):
        if not text:
            continue
        f = _fitted_font(d, text, w - 2 * margin, size)
        stroke = max(1, f.size // 12)
        x0, y0, x1, y1 = d.textbbox((0, 0), text, font=f, stroke_width=stroke)
        x = (w - (x1 - x0)) // 2 - x0
        y = margin - y0 if at_top else h - margin - y1
        d.text((x, y), text, font=f, fill=(255, 255, 255),
               stroke_width=stroke, stroke_fill=(0, 0, 0))
    return out
