"""Fit any picture to an SSTV mode's frame without distorting it."""

from __future__ import annotations

from PIL import Image, ImageOps


def fit_to_frame(img: Image.Image, width: int, height: int, how: str = "crop") -> Image.Image:
    """Return an RGB image of exactly width x height.

    how="crop":      fill the frame, trimming the edges that don't fit (centred)
    how="letterbox": show the whole picture, padding with black bars
    """
    img = ImageOps.exif_transpose(img).convert("RGB")   # honour phone rotation
    if how == "crop":
        return ImageOps.fit(img, (width, height), Image.Resampling.LANCZOS)
    if how == "letterbox":
        return ImageOps.pad(img, (width, height), Image.Resampling.LANCZOS, color=(0, 0, 0))
    raise ValueError(f"unknown fit {how!r}; use 'crop' or 'letterbox'")
