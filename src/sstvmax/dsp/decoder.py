"""SSTV decoder (RX): audio samples -> image.

Pipeline
1. demodulate: mix the audio down around 1900 Hz, low-pass, and keep the
   phase step between samples, so the frequency over any window can be read.
2. find_vis: locate the VIS header, read the mode code, and measure the
   leader tone to learn how far off-tune the signal is (mistuning).
3. track syncs: search for each line's sync pulse near where it should be,
   then fit a straight line through the sync positions. The fitted slope
   is the *actual* line period, which removes slant from sound-card clock
   error. Lines whose sync was lost in noise still land in the right place.
4. read pixels: average the frequency over each pixel's time slot.

This first version decodes a buffer offline. The live receiver will run the
same steps over a growing buffer.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PIL import Image
from scipy.signal import firwin

from .encoder import VIS_BIT_MS, VIS_ONE_HZ, VIS_ZERO_HZ
from .modes import LEADER_HZ, SYNC_HZ, Mode, hz_to_value, mode_by_vis

CENTER_HZ = 1900.0
LOWPASS_HZ = 1100.0

SYNC_SEARCH_MS = 8.0       # how far from the predicted position to look
SYNC_OUTLIER_MS = 1.5      # residual beyond which a sync is ignored in the fit
MAX_MISTUNE_HZ = 150.0


@dataclass
class DecodeResult:
    mode: Mode
    image: Image.Image
    start_sample: int          # first sample after the VIS stop bit
    end_sample: int            # last sample used
    freq_offset_hz: float      # measured mistuning (+ = signal too high)
    slant_ppm: float           # measured clock error between TX and RX
    lines_synced: int          # lines with a usable sync pulse
    lines_received: int        # lines with audio present at all


# ---------------------------------------------------------------- demodulate
#
# Frequency is measured from the phase step between samples LAG apart:
#     p[n] = z[n] * conj(z[n - LAG]),   f = angle(p) / (2*pi*LAG/rate) + 1900
# Any time window's frequency is taken from the angle of the SUM of p over the
# window, not by averaging per-sample frequencies. Noise samples have small,
# randomly pointed p and mostly cancel, so there are no FM "clicks", and this
# holds up far better near the noise floor.

LAG_S = 1.0 / 6000.0       # 8 samples at 48 kHz; keeps |f - 1900| < 3 kHz unambiguous


class FreqTrack:
    """Cumulative phase-step products; gives the frequency over any window."""

    def __init__(self, samples: np.ndarray, rate: int):
        x = np.asarray(samples, dtype=np.float64)
        n = np.arange(len(x))
        z = x * np.exp(-2j * np.pi * CENTER_HZ * n / rate)
        taps = firwin(int(rate * 0.003) | 1, LOWPASS_HZ, fs=rate)
        z = np.convolve(z, taps, mode="same")
        self.dec = max(1, rate // 6000)          # baseband kept at ~6 kHz for spectra
        self.zd = z[:: self.dec].astype(np.complex64)
        self.lag = max(1, int(round(rate * LAG_S)))
        p = np.zeros(len(z), dtype=np.complex128)
        p[self.lag:] = z[self.lag:] * np.conj(z[:-self.lag])
        self.c = np.empty(len(p) + 1, dtype=np.complex128)
        self.c[0] = 0
        np.cumsum(p, out=self.c[1:])
        self.rate = rate
        self.n = len(p)
        self._k = rate / (2 * np.pi * self.lag)

    def _to_hz(self, s):
        return np.angle(s) * self._k + CENTER_HZ

    def mean_hz(self, starts, length: int):
        """Frequency over [s, s+length) for integer starts."""
        starts = np.asarray(starts)
        return self._to_hz(self.c[starts + length] - self.c[starts])

    def span_hz(self, a, b):
        """Frequency over [a, b) for fractional positions (any array shape)."""
        a = np.clip(a, 0, self.n)
        b = np.clip(b, 0, self.n)
        idx = np.arange(self.n + 1)
        ca = np.interp(a, idx, self.c.real) + 1j * np.interp(a, idx, self.c.imag)
        cb = np.interp(b, idx, self.c.real) + 1j * np.interp(b, idx, self.c.imag)
        return self._to_hz(cb - ca)


def demodulate(samples: np.ndarray, rate: int) -> FreqTrack:
    return FreqTrack(samples, rate)


# ---------------------------------------------------------------------- VIS

@dataclass
class VisMatch:
    code: int
    start_bit: int        # sample where the VIS start bit begins
    image_start: int      # sample where the image begins
    freq_offset_hz: float
    score: float          # 0..1, how cleanly the VIS tones stood out


def tone_spectrogram(track: FreqTrack, win_ms: float = 24.0, hop_ms: float = 1.0,
                     lo_hz: float = 1000.0, hi_hz: float = 2150.0, nfft: int = 512):
    """Power spectrum over time from the ~6 kHz baseband.

    Returns (P, freqs_hz, hop_samples): P[t, i] is the power at freqs_hz[i] in the
    window starting at full-rate sample t * hop_samples. Also feeds the waterfall.
    """
    rd = track.rate / track.dec
    win = int(round(win_ms * rd / 1000))
    hop = max(1, int(round(hop_ms * rd / 1000)))
    zd = track.zd
    nfr = max(0, (len(zd) - win) // hop + 1)
    bin_hz = np.fft.fftfreq(nfft, 1 / rd) + CENTER_HZ
    keep = np.flatnonzero((bin_hz >= lo_hz) & (bin_hz <= hi_hz))
    keep = keep[np.argsort(bin_hz[keep])]
    w = np.hanning(win).astype(np.float32)
    P = np.empty((nfr, len(keep)), dtype=np.float32)
    chunk = 8192
    for f0 in range(0, nfr, chunk):
        f1 = min(nfr, f0 + chunk)
        idx = (np.arange(f0, f1) * hop)[:, None] + np.arange(win)[None, :]
        X = np.fft.fft(zd[idx] * w, n=nfft, axis=1)[:, keep]
        P[f0:f1] = (X.real ** 2 + X.imag ** 2)
    return P, bin_hz[keep], hop * track.dec


VIS_MIN_SCORE = 0.35       # mean fraction of window power on the expected tones
VIS_MAX_SHIFT_HZ = 150.0   # mistuning searched


def find_vis(track: FreqTrack, search_from: int = 0) -> VisMatch | None:
    """Find the first VIS header at or after search_from.

    Works on tone energy, not frequency estimates, which are pulled toward the
    band centre by noise. Each 30 ms element is scored by the fraction of a
    24 ms window's power that sits on the tone it should carry; leader windows
    likewise on 1900 Hz. Mistuning up to +-150 Hz is searched as bin shifts.
    """
    P, fz, hop = tone_spectrogram(track)
    if len(P) < 700:
        return None
    res = fz[1] - fz[0]
    ptot = P.sum(axis=1) + 1e-30
    P_raw = P
    # a Hann-windowed tone spreads over ~7 bins: score the power within +-3 bins
    # (np.roll wraps at the band edges; columns within 3 of an edge are never used)
    P = sum(np.roll(P, s_, axis=1) for s_ in range(-3, 4))
    hop_ms = hop * 1000.0 / track.rate
    fr = lambda ms: int(round(ms / hop_ms))            # ms -> frames
    T = len(P)
    t0 = max(fr(300), int(search_from // hop))
    t1 = T - fr(300) - 1
    if t1 <= t0:
        return None
    t = np.arange(t0, t1)

    def col(hz):
        return int(round((hz - fz[0]) / res))

    best_score = np.full(len(t), -1.0)
    best_shift = np.zeros(len(t), dtype=int)
    max_shift = int(VIS_MAX_SHIFT_HZ / res)
    for sh in range(-max_shift, max_shift + 1):
        c11, c12, c13, c19 = (col(h) + sh for h in (VIS_ONE_HZ, SYNC_HZ, VIS_ZERO_HZ, LEADER_HZ))
        if min(c11, c12, c13, c19) < 3 or max(c11, c12, c13, c19) >= P.shape[1] - 3:
            continue
        frac = lambda c, off: P[t + off, c] / ptot[t + off]
        lead = np.mean([frac(c19, fr(-290 + 26 * j)) for j in range(10)], axis=0)
        el = [frac(c12, fr(3))]
        for k in range(1, 9):
            o = fr(30 * k + 3)
            el.append(np.maximum(frac(c11, o), frac(c13, o)))
        el.append(frac(c12, fr(273)))
        score = 0.3 * lead + 0.7 * np.mean(el, axis=0)
        better = score > best_score
        best_score[better] = score[better]
        best_shift[better] = sh

    good = np.flatnonzero(best_score > VIS_MIN_SCORE)
    while len(good):
        cluster = good[t[good] < t[good[0]] + fr(400)]
        i = cluster[np.argmax(best_score[cluster])]
        ti, sh = int(t[i]), int(best_shift[i])
        c11, c13 = col(VIS_ONE_HZ) + sh, col(VIS_ZERO_HZ) + sh
        bits = [int(P[ti + fr(30 * k + 3), c11] > P[ti + fr(30 * k + 3), c13]) for k in range(1, 9)]
        P_lead = P_raw
        if sum(bits[:7]) % 2 == bits[7]:
            code = sum(b << k for k, b in enumerate(bits[:7]))
            # fine mistuning: parabolic peak of the averaged leader spectrum
            lead_spec = P_lead[ti + fr(-290): ti - fr(10)].mean(axis=0)
            c = col(LEADER_HZ) + sh
            c = c - 2 + int(np.argmax(lead_spec[c - 2: c + 3]))
            y0, y1, y2 = np.log(lead_spec[c - 1: c + 2] + 1e-30)
            d = 0.5 * (y0 - y2) / (y0 - 2 * y1 + y2) if (y0 - 2 * y1 + y2) != 0 else 0.0
            offset = fz[c] + float(np.clip(d, -1, 1)) * res - LEADER_HZ
            start = ti * hop
            bit = int(round(VIS_BIT_MS * track.rate / 1000))
            return VisMatch(code=int(code), start_bit=start, image_start=start + 10 * bit,
                            freq_offset_hz=float(offset), score=float(best_score[i]))
        good = good[t[good] >= t[i] + fr(300)]
    return None


# --------------------------------------------------------------- sync track

def _track_syncs(track: FreqTrack, mode: Mode, image_start: int, offset_hz: float):
    """Return (a, b, n_synced): sync of line k starts at sample a + b*k."""
    ms = track.rate / 1000.0
    T_nom = mode.line_ms * ms
    ns = int(round(mode.sync_ms * ms))
    win = int(round(SYNC_SEARCH_MS * ms))
    a = image_start + (mode.preamble_ms + mode.sync_offset_ms) * ms
    b = T_nom

    found_k: list[int] = []
    found_pos: list[float] = []
    n = track.n
    for k in range(mode.height):
        pred = a + b * k
        lo = int(pred) - win
        hi = int(pred) + win
        if lo < 0 or hi + ns >= n:
            if hi + ns >= n:
                break
            continue
        starts = np.arange(lo, hi + 1)
        m = track.mean_hz(starts, ns) - offset_hz
        j = int(np.argmin(m))
        found_k.append(k)
        found_pos.append(float(starts[j]))
        if len(found_k) >= 8:
            b, a = np.polyfit(found_k, found_pos, 1)
        else:
            a = found_pos[-1] - b * k

    if len(found_k) < 2:
        return a, b, len(found_k)

    # final robust fit over the whole image
    kk = np.array(found_k, dtype=float)
    pp = np.array(found_pos)
    keep = np.ones(len(kk), dtype=bool)
    for _ in range(4):
        b, a = np.polyfit(kk[keep], pp[keep], 1)
        resid = np.abs(pp - (a + b * kk))
        new_keep = resid < SYNC_OUTLIER_MS * ms
        if new_keep.sum() < 2 or (new_keep == keep).all():
            break
        keep = new_keep
    return a, b, int(keep.sum())


# ------------------------------------------------------------------- decode

def decode_from(
    track: FreqTrack, mode: Mode, image_start: int, offset_hz: float = 0.0
) -> DecodeResult:
    """Decode one image whose first line begins at image_start."""
    ms = track.rate / 1000.0
    T_nom = mode.line_ms * ms
    a, b, n_synced = _track_syncs(track, mode, image_start, offset_hz)
    scale = b / T_nom
    n = track.n

    rgb = np.zeros((mode.height, mode.width, 3), dtype=np.uint8)
    line_start = a + b * np.arange(mode.height) - mode.sync_offset_ms * ms * scale
    lines_received = 0

    t = 0.0
    for seg in mode.line:
        if seg.kind == "scan":
            edges = t + np.arange(mode.width + 1) * (seg.ms / mode.width)
            pos = line_start[:, None] + edges[None, :] * ms * scale      # (H, W+1)
            inside = pos[:, -1] < n
            mean_hz = track.span_hz(pos[:, :-1], pos[:, 1:]) - offset_hz
            vals = np.clip(np.round(hz_to_value(mean_hz)), 0, 255).astype(np.uint8)
            vals[~inside] = 0
            rgb[:, :, seg.channel] = vals
            lines_received = max(lines_received, int(inside.sum()))
        t += seg.ms

    end = int(min(n, line_start[-1] + T_nom * scale))
    return DecodeResult(
        mode=mode,
        image=Image.fromarray(rgb, "RGB"),
        start_sample=int(image_start),
        end_sample=end,
        freq_offset_hz=offset_hz,
        slant_ppm=(scale - 1.0) * 1e6,
        lines_synced=n_synced,
        lines_received=lines_received,
    )


def decode(samples: np.ndarray, rate: int, search_from: int = 0) -> DecodeResult | None:
    """Find the first VIS header in the audio and decode the image after it."""
    track = demodulate(samples, rate)
    vis = find_vis(track, search_from)
    if vis is None:
        return None
    mode = mode_by_vis(vis.code)
    if mode is None:
        return None
    return decode_from(track, mode, vis.image_start, vis.freq_offset_hz)
