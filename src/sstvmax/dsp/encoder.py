"""SSTV encoder (TX): RGB image -> audio samples.

The whole transmission is rendered up front and played afterwards. Tones are
phase-continuous, and every segment boundary is placed from the *cumulative*
ideal time, so rounding to whole samples never accumulates into slant.
"""

from __future__ import annotations

import numpy as np

from .modes import LEADER_HZ, SYNC_HZ, Mode, rgb_to_ycc, value_to_hz

DEFAULT_RATE = 48000

VIS_BIT_MS = 30.0
VIS_ONE_HZ = 1100.0
VIS_ZERO_HZ = 1300.0


def vis_tones(code: int) -> list[tuple[float, float]]:
    """(hz, ms) list for the VIS header: leader, break, leader, start, 7 data bits
    LSB first, even parity, stop."""
    bits = [(code >> i) & 1 for i in range(7)]
    parity = sum(bits) % 2
    out = [(LEADER_HZ, 300.0), (SYNC_HZ, 10.0), (LEADER_HZ, 300.0), (SYNC_HZ, VIS_BIT_MS)]
    out += [(VIS_ONE_HZ if b else VIS_ZERO_HZ, VIS_BIT_MS) for b in bits]
    out += [(VIS_ONE_HZ if parity else VIS_ZERO_HZ, VIS_BIT_MS), (SYNC_HZ, VIS_BIT_MS)]
    return out


def _image_tones(mode: Mode, rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Frequencies and durations (ms) for every tone in the image part."""
    freqs: list[np.ndarray] = []
    durs: list[np.ndarray] = []

    def add_tone(hz, ms):
        freqs.append(np.array([hz]))
        durs.append(np.array([ms]))

    for s in mode.preamble:
        add_tone(s.hz, s.ms)

    if mode.color == "yuv420":
        luma, cr, cb = rgb_to_ycc(rgb)
        h = mode.height - mode.height % 2
        # each line pair shares one R-Y line (sent on the even line) and one
        # B-Y line (sent on the odd one): the average of the two rows
        cr2 = (cr[0:h:2] + cr[1:h:2]) / 2
        cb2 = (cb[0:h:2] + cb[1:h:2]) / 2
        chroma = np.empty_like(luma)
        chroma[0:h:2], chroma[1:h:2] = cr2, cb2
        planes = np.stack([luma, chroma], axis=-1)
    else:
        planes = rgb.astype(np.float64)

    for y in range(mode.height):
        odd = y % 2 == 1
        for s in mode.line:
            if s.kind == "tone":
                add_tone(s.odd_hz if (odd and s.odd_hz is not None) else s.hz, s.ms)
            else:
                freqs.append(value_to_hz(planes[y, :, s.channel]))
                durs.append(np.full(mode.width, s.ms / mode.width))
    return np.concatenate(freqs), np.concatenate(durs)


def encode(
    image,
    mode: Mode,
    rate: int = DEFAULT_RATE,
    gain: float = 0.8,
    with_vis: bool = True,
) -> np.ndarray:
    """Render an image as SSTV audio.

    image: a PIL image or an (H, W, 3) uint8 array, already at the mode's size.
    gain:  peak amplitude, 0..1 (the in-app TX gain slider).
    Returns float32 samples in [-gain, gain].
    """
    rgb = np.asarray(image.convert("RGB") if hasattr(image, "convert") else image)
    if rgb.shape[:2] != (mode.height, mode.width):
        raise ValueError(
            f"{mode.name} needs a {mode.width}x{mode.height} image, got "
            f"{rgb.shape[1]}x{rgb.shape[0]}"
        )

    f_img, d_img = _image_tones(mode, rgb)
    if with_vis:
        vis = vis_tones(mode.vis)
        f_vis = np.array([f for f, _ in vis])
        d_vis = np.array([d for _, d in vis])
        f_all = np.concatenate([f_vis, f_img])
        d_all = np.concatenate([d_vis, d_img])
    else:
        f_all, d_all = f_img, d_img

    # Sample boundaries from cumulative ideal time -> no rounding drift.
    ends = np.round(np.cumsum(d_all) * rate / 1000.0).astype(np.int64)
    counts = np.diff(np.concatenate([[0], ends]))
    inst_hz = np.repeat(f_all, counts)

    phase = 2.0 * np.pi * np.cumsum(inst_hz) / rate
    return (gain * np.sin(phase)).astype(np.float32)
