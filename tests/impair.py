"""Test helpers: a test pattern and simulated radio-path impairments."""

import numpy as np
from PIL import Image, ImageDraw
from scipy.signal import hilbert


def make_test_pattern(w=320, h=256) -> Image.Image:
    """Colour bars on top, a grey ramp, then a hue sweep with fine detail."""
    img = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(img)
    bars = [(255, 255, 255), (255, 255, 0), (0, 255, 255), (0, 255, 0),
            (255, 0, 255), (255, 0, 0), (0, 0, 255), (0, 0, 0)]
    bw = w / len(bars)
    for i, col in enumerate(bars):
        d.rectangle([int(i * bw), 0, int((i + 1) * bw) - 1, h // 3], fill=col)
    for x in range(w):
        v = int(255 * x / (w - 1))
        d.line([x, h // 3 + 1, x, 2 * h // 3], fill=(v, v, v))
    arr = np.asarray(img).copy()
    y0 = 2 * h // 3 + 1
    xs = np.arange(w)
    for y in range(y0, h):
        arr[y, :, 0] = (127 + 127 * np.sin(xs / 9.0 + y / 7.0)).astype(np.uint8)
        arr[y, :, 1] = (127 + 127 * np.sin(xs / 13.0)).astype(np.uint8)
        arr[y, :, 2] = int(255 * (y - y0) / (h - y0))
    return Image.fromarray(arr)


def add_noise(x, snr_db, rate, bw_hz=2500.0, seed=0):
    """White noise at snr_db measured in a bw_hz (SSB-filter-like) bandwidth."""
    rng = np.random.default_rng(seed)
    ps = np.mean(x.astype(np.float64) ** 2)
    sigma2 = ps / 10 ** (snr_db / 10) * (rate / 2) / bw_hz
    return x + rng.normal(0, np.sqrt(sigma2), len(x))


def clock_drift(x, ppm):
    """Resample as if the RX sound card runs ppm fast relative to the TX."""
    r = 1 + ppm * 1e-6
    n = int(len(x) * r)
    return np.interp(np.arange(n) / r, np.arange(len(x)), x)


def mistune(x, hz, rate):
    """Shift every tone by hz (as if the receiver is off frequency)."""
    t = np.arange(len(x)) / rate
    return np.real(hilbert(x) * np.exp(2j * np.pi * hz * t))


def pad(x, rate, before_s=1.0, after_s=1.0, seed=1):
    """Silence (light noise) around the transmission, like real receive audio."""
    rng = np.random.default_rng(seed)
    a = rng.normal(0, 1e-3, int(before_s * rate))
    b = rng.normal(0, 1e-3, int(after_s * rate))
    return np.concatenate([a, x, b])


def mean_abs_error(a: Image.Image, b: Image.Image) -> float:
    return float(np.mean(np.abs(np.asarray(a, float) - np.asarray(b, float))))
