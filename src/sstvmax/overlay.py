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


INSET_CORNERS = ["bottom left", "bottom right", "top left", "top right"]


def _paste_inset(out: Image.Image, inset: Image.Image, corner: str, margin: int) -> tuple[int, int]:
    """Paste a bordered thumbnail of inset into a corner of out; returns its
    (width, height) including the border."""
    w, h = out.size
    tw = w // 3
    th = max(1, round(tw * inset.height / inset.width))
    th = min(th, h // 2)
    thumb = inset.convert("RGB").resize((tw, th), Image.LANCZOS)
    b = max(1, w // 160)                          # 2 px on a 320-wide picture
    framed = Image.new("RGB", (tw + 4 * b, th + 4 * b), (0, 0, 0))
    framed.paste(Image.new("RGB", (tw + 2 * b, th + 2 * b), (255, 255, 255)), (b, b))
    framed.paste(thumb, (2 * b, 2 * b))
    fw, fh = framed.size
    x = margin if "left" in corner else w - margin - fw
    y = margin if "top" in corner else h - margin - fh
    out.paste(framed, (x, y))
    return fw, fh


def render(img: Image.Image, top: str, bottom: str,
           inset: Image.Image | None = None, corner: str = "bottom left") -> Image.Image:
    """Draw an (already expanded) top and bottom line over a copy of img, and
    optionally a thumbnail (inset) in one corner. The text line on the inset's
    edge is fitted into the space beside it, so nothing overlaps."""
    out = img.convert("RGB").copy()
    d = ImageDraw.Draw(out)
    w, h = out.size
    size = max(10, h // 9)                       # 28 px on a 256-line picture
    margin = max(4, w // 40)
    inset_w = 0
    if inset is not None:
        inset_w, _ = _paste_inset(out, inset, corner, margin)
    for text, at_top in ((top, True), (bottom, False)):
        if not text:
            continue
        x_lo, x_hi = margin, w - margin           # space the line may use
        if inset_w and (("top" in corner) == at_top):
            if "left" in corner:
                x_lo = 2 * margin + inset_w
            else:
                x_hi = w - 2 * margin - inset_w
        f = _fitted_font(d, text, x_hi - x_lo, size)
        stroke = max(1, f.size // 12)
        x0, y0, x1, y1 = d.textbbox((0, 0), text, font=f, stroke_width=stroke)
        x = x_lo + ((x_hi - x_lo) - (x1 - x0)) // 2 - x0
        y = margin - y0 if at_top else h - margin - y1
        d.text((x, y), text, font=f, fill=(255, 255, 255),
               stroke_width=stroke, stroke_fill=(0, 0, 0))
    return out
