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
from .modes import (CHROMA, LEADER_HZ, LUMA, SYNC_HZ, Mode, hz_to_value, mode_by_vis,
                    ycc_to_rgb)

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
    sync_a: float = 0.0        # fitted sync of line k starts at track sample
    sync_b: float = 0.0        #   sync_a + sync_b * k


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

    def tone_fraction(self, starts, length: int, hz: float):
        """Fraction of the power over [s, s+length) that sits at hz: a matched
        filter, near 1 for that tone and about 1/(samples) for noise. Unlike a
        frequency reading it isn't pulled toward the band centre by noise.
        Positions are full-rate samples (computed on the ~6 kHz baseband)."""
        key = int(round(hz))
        if not hasattr(self, "_tone"):
            self._tone: dict[int, np.ndarray] = {}
            p = np.abs(self.zd.astype(np.complex128)) ** 2
            self._pow = np.concatenate([[0.0], np.cumsum(p)])
        if key not in self._tone:
            rd = self.rate / self.dec
            n = np.arange(len(self.zd))
            y = self.zd.astype(np.complex128) * np.exp(-2j * np.pi * (key - CENTER_HZ) * n / rd)
            self._tone[key] = np.concatenate([[0j], np.cumsum(y)])
        c = self._tone[key]
        L = max(2, int(round(length / self.dec)))
        i = np.clip(np.asarray(starts) // self.dec, 0, len(self.zd) - L).astype(int)
        num = np.abs(c[i + L] - c[i]) ** 2
        return num / (L * (self._pow[i + L] - self._pow[i]) + 1e-30)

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
VIS_MIN_PART = 0.15        # leader, start bit and stop bit must each reach this
VIS_BIT_RATIO = 3.0        # typical (geometric mean) power ratio of a bit's tone to the other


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
        # every part must be there: a steady tone near 1100-1300 Hz would
        # otherwise read as a header of all-equal bits (code 0 or 127)
        score = np.where(np.minimum.reduce([lead, el[0], el[-1]]) > VIS_MIN_PART, score, 0.0)
        better = score > best_score
        best_score[better] = score[better]
        best_shift[better] = sh

    good = np.flatnonzero(best_score > VIS_MIN_SCORE)
    while len(good):
        cluster = good[t[good] < t[good[0]] + fr(400)]
        i = cluster[np.argmax(best_score[cluster])]
        ti, sh = int(t[i]), int(best_shift[i])
        c11, c13 = col(VIS_ONE_HZ) + sh, col(VIS_ZERO_HZ) + sh
        p1 = np.array([P[ti + fr(30 * k + 3), c11] for k in range(1, 9)])
        p0 = np.array([P[ti + fr(30 * k + 3), c13] for k in range(1, 9)])
        bits = [int(v) for v in p1 > p0]
        ratio = np.maximum(p1, p0) / (np.minimum(p1, p0) + 1e-30)
        # clear bits overall (noise gives near-ties on most bits); one bit can
        # be weak in a selective fade
        decisive = bool(np.exp(np.mean(np.log(ratio))) >= VIS_BIT_RATIO and ratio.min() >= 1.2)
        P_lead = P_raw
        if decisive and sum(bits[:7]) % 2 == bits[7]:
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
        starts = np.arange(lo, hi + 1, track.dec)
        fr = track.tone_fraction(starts, ns, SYNC_HZ + offset_hz)
        j = int(np.argmax(fr))
        pos = float(starts[j])
        if 0 < j < len(fr) - 1:                     # parabolic peak, sub-step
            y0, y1, y2 = fr[j - 1], fr[j], fr[j + 1]
            den = y0 - 2 * y1 + y2
            if den < 0:
                pos += 0.5 * (y0 - y2) / den * track.dec
        found_k.append(k)
        found_pos.append(pos)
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
    track: FreqTrack, mode: Mode, image_start: int, offset_hz: float = 0.0,
    sync_fit: tuple[float, float, int] | None = None,
) -> DecodeResult:
    """Decode one image whose first line begins at image_start.

    sync_fit (a, b, n_synced) skips sync tracking and uses a known fit: the
    sync of line k starts at track sample a + b*k."""
    ms = track.rate / 1000.0
    T_nom = mode.line_ms * ms
    if sync_fit is None:
        a, b, n_synced = _track_syncs(track, mode, image_start, offset_hz)
    else:
        a, b, n_synced = sync_fit
    scale = b / T_nom
    n = track.n

    planes = np.zeros((mode.height, mode.width, 3))
    line_start = a + b * np.arange(mode.height) - mode.sync_offset_ms * ms * scale
    lines_received = 0
    odd_line = None              # per line: does its separator say "odd"? (Robot)
    sep_known = None

    t = 0.0
    for seg in mode.line:
        if seg.kind == "scan":
            edges = t + np.arange(mode.width + 1) * (seg.ms / mode.width)
            pos = line_start[:, None] + edges[None, :] * ms * scale      # (H, W+1)
            inside = pos[:, -1] < n
            mean_hz = track.span_hz(pos[:, :-1], pos[:, 1:]) - offset_hz
            vals = np.clip(hz_to_value(mean_hz), 0, 255)
            vals[~inside] = 0
            planes[:, :, seg.channel] = vals
            lines_received = max(lines_received, int(inside.sum()))
        elif seg.odd_hz is not None:
            p0 = line_start + (t + 0.2 * seg.ms) * ms * scale
            p1 = line_start + (t + 0.8 * seg.ms) * ms * scale
            ok = p1 < n
            f = np.full(mode.height, np.nan)
            f[ok] = track.span_hz(p0[ok], p1[ok]) - offset_hz
            odd_line = np.abs(f - seg.odd_hz) < np.abs(f - seg.hz)
            odd_line[~ok] = False
            sep_known = ok
        t += seg.ms

    if mode.color == "yuv420":
        rgb = _robot_to_rgb(planes, odd_line, sep_known, lines_received)
    else:
        rgb = np.round(planes).astype(np.uint8)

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
        sync_a=float(a),
        sync_b=float(b),
    )


def _smooth_rows(x: np.ndarray, k: int) -> np.ndarray:
    """Moving average of k pixels along each row (edges repeated)."""
    pad = np.pad(x, ((0, 0), (k // 2, k // 2)), mode="edge")
    c = np.cumsum(np.pad(pad, ((0, 0), (1, 0))), axis=1)
    return (c[:, k:] - c[:, :-k]) / k


def _robot_to_rgb(planes, odd_line, known, lines_received) -> np.ndarray:
    """Luma plus alternating R-Y / B-Y chroma lines -> RGB.

    Line k's chroma is R-Y if k is even. A picture started from its syncs may
    be a line out, so the separators (1500 Hz before R-Y, 2300 before B-Y)
    decide by majority whether the pairing is shifted by one."""
    h = planes.shape[0]
    # Robot pixels are short (chroma 0.14 ms), shorter than the demodulator can
    # resolve, so neighbouring values are mostly noise apart: averaging a few
    # cuts noise by about a third and barely softens a clean picture
    luma = _smooth_rows(planes[:, :, LUMA], 3)
    chroma = _smooth_rows(planes[:, :, CHROMA], 5)
    k = np.arange(h)
    shift = 0
    if odd_line is not None:
        use = known & (k < lines_received)
        if use.any() and np.mean(odd_line[use] == (k[use] % 2 == 1)) < 0.5:
            shift = 1
    cr = np.full_like(luma, 128.0)
    cb = np.full_like(luma, 128.0)
    # line k carries R-Y when (k + shift) is even; it and its partner share it
    for first in range(-shift, h, 2):
        rows = [r for r in (first, first + 1) if 0 <= r < h]
        ry, by = first, first + 1
        if 0 <= ry < h:
            cr[rows] = chroma[ry]
        if 0 <= by < h:
            cb[rows] = chroma[by]
    rgb = ycc_to_rgb(luma, cr, cb)
    rgb[k >= lines_received] = 0
    return rgb


# ------------------------------------------------------ start without a VIS
#
# A VIS header lasts under a second and is easily lost in a fade. The sync
# pulses repeat every line, so a picture can also be recognised by a train of
# 1200 Hz pulses at one mode's line period. This catches a picture whose header
# was missed, or one tuned into partway through.
#
# A pulse is judged by the fraction of power at the sync tone (a matched
# filter), not by a frequency reading, which noise pulls toward the band
# centre. A steady interfering tone near 1200 Hz looks like a pulse at every
# position, which the contrast test (pulses at one phase of the line only)
# rejects.

SYNC_STEP_MS = 0.5         # grid on which sync pulses are looked for
SYNC_POOL_MS = 1.0         # tolerance on each pulse's position
SYNC_FRACTION = 0.3        # a pulse: this much of the window's power at the sync tone
SYNC_SLANT_PPM = 1000.0    # clock error searched
SYNC_MIN_FRACTION = 0.6    # fraction of lines in the window with a pulse
SYNC_MAX_BACKGROUND = 0.25 # typical fraction at other phases of the line
SYNC_WINDOW_S = 8.0        # the pulse train looked for is this long
SYNC_MIN_LINES = 10
SYNC_GAP_LINES = 6         # fewer than half of this many lines with a pulse = outside the picture


@dataclass
class SyncMatch:
    mode: Mode
    image_start: int       # sample where the first line found begins
    freq_offset_hz: float
    fraction: float        # fraction of lines in the window with a pulse


def sync_hits(track: FreqTrack, pos, mode: Mode, offset_hz: float | None = None):
    """For sync positions pos (samples): was a sync pulse there, within the
    pooling tolerance? Returns (hit bool array, best tone fraction).

    With offset_hz None, mistuning up to MAX_MISTUNE_HZ is allowed."""
    ms = track.rate / 1000.0
    ns = max(2, int(round(mode.sync_ms * ms)))
    pool = int(round(SYNC_POOL_MS * ms))
    pos = np.asarray(np.round(pos), dtype=int)
    hit = np.zeros(len(pos), dtype=bool)
    best = np.zeros(len(pos))
    ok = (pos - pool >= 0) & (pos + pool + ns <= track.n)
    if not ok.any():
        return hit, best
    freqs = _sync_freqs(mode) if offset_hz is None else [SYNC_HZ + offset_hz]
    b = np.zeros(ok.sum())
    for f in freqs:
        for d in range(-pool, pool + 1, max(1, track.dec)):
            b = np.maximum(b, track.tone_fraction(pos[ok] + d, ns, f))
    best[ok] = b
    hit[ok] = b > SYNC_FRACTION
    return hit, best


def _locate_syncs(track: FreqTrack, pos, mode: Mode, offset_hz: float) -> np.ndarray:
    """Refine sync positions: the peak of the sync matched filter within the
    pooling tolerance of each."""
    ms = track.rate / 1000.0
    ns = max(2, int(round(mode.sync_ms * ms)))
    pool = int(round(2 * SYNC_POOL_MS * ms))
    out = []
    for p in np.asarray(pos, dtype=float):
        st = np.arange(int(p) - pool, int(p) + pool + 1, track.dec)
        st = st[(st >= 0) & (st + ns <= track.n)]
        if len(st) == 0:
            out.append(p)
            continue
        fr = track.tone_fraction(st, ns, SYNC_HZ + offset_hz)
        out.append(float(st[int(np.argmax(fr))]))
    return np.array(out)


def _sync_freqs(mode: Mode) -> list[float]:
    """Frequencies to try for a sync pulse of unknown mistuning: spaced so the
    matched filter (about 1/sync-length wide) never misses one."""
    step = max(25.0, 300.0 / mode.sync_ms)            # 60 Hz for Martin, 33 for Scottie
    n = int(np.ceil(MAX_MISTUNE_HZ / step))
    return [SYNC_HZ + k * step for k in range(-n, n + 1)]


def find_sync_start(track: FreqTrack, modes, search_from: int = 0) -> SyncMatch | None:
    """Look for a train of sync pulses in the last SYNC_WINDOW_S of the track,
    then walk back to where the pulses began."""
    ms = track.rate / 1000.0
    win_end = track.n
    win_start = win_end - int(SYNC_WINDOW_S * 1000 * ms)
    if win_start < max(0, search_from):
        return None
    step = SYNC_STEP_MS * ms
    pool = max(1, int(round(SYNC_POOL_MS / SYNC_STEP_MS)))
    best = None
    for mode in modes:
        ns = max(2, int(round(mode.sync_ms * ms)))
        ng = int((win_end - ns - win_start) / step)
        gpos = (win_start + np.arange(ng) * step).astype(int)
        frac = np.zeros(ng)
        for f in _sync_freqs(mode):
            frac = np.maximum(frac, track.tone_fraction(gpos, ns, f))
        ind = frac > SYNC_FRACTION
        padded = np.concatenate([np.zeros(pool, bool), ind, np.zeros(pool, bool)])
        pooled = np.zeros(ng, dtype=bool)
        for d in range(2 * pool + 1):
            pooled |= padded[d: d + ng]
        T = mode.line_ms * ms
        n_lines = int((ng * step) / (T * (1 + SYNC_SLANT_PPM * 1e-6))) - 1
        if n_lines < SYNC_MIN_LINES:
            continue
        phases = np.arange(int(T / step))
        for e in np.linspace(-SYNC_SLANT_PPM, SYNC_SLANT_PPM, 11) * 1e-6:
            Te = T * (1 + e)
            idx = np.round((phases[:, None] * step + np.arange(n_lines)[None, :] * Te) / step).astype(int)
            lf = pooled[idx].mean(axis=1)
            i = int(np.argmax(lf))
            if np.median(lf) > SYNC_MAX_BACKGROUND:
                continue                     # 1200 Hz everywhere: not sync pulses
            if best is None or lf[i] > best[0]:
                best = (float(lf[i]), mode, Te, win_start + phases[i] * step, n_lines)
    if best is None or best[0] < SYNC_MIN_FRACTION:
        return None
    _, mode, Te, p0, n_lines = best

    # mistuning: the frequency at which the pulses line up best
    k = np.arange(n_lines)
    hit, _ = sync_hits(track, p0 + k * Te, mode)
    if not hit.any():
        return None
    pos = np.round(p0 + k[hit] * Te).astype(int)
    ms_ = track.rate / 1000.0
    ns_ = max(2, int(round(mode.sync_ms * ms_)))
    cands = np.arange(-MAX_MISTUNE_HZ, MAX_MISTUNE_HZ + 1, 10.0)
    score = [np.mean(np.max([track.tone_fraction(pos + d, ns_, SYNC_HZ + c)
                             for d in range(-int(SYNC_POOL_MS * ms_), int(SYNC_POOL_MS * ms_) + 1,
                                            max(1, track.dec))], axis=0)) for c in cands]
    offset = float(cands[int(np.argmax(score))])
    hit, _ = sync_hits(track, p0 + k * Te, mode, offset)
    fraction = float(hit.mean())
    if fraction < SYNC_MIN_FRACTION:
        return None

    # measure the pulses found precisely and fit the line period (the search
    # grid's period is only good to ~200 ppm, which drifts over many lines)
    kk = np.flatnonzero(hit)
    # only the continuous run of pulses ending at the latest one: a stray
    # noise hit before a gap isn't part of the picture
    run_start = int(kk[-1])
    for j in range(int(kk[-1]), -1, -1):
        if hit[j: j + SYNC_GAP_LINES].mean() < 0.5:
            break
        if hit[j]:
            run_start = j
    kk = kk[kk >= run_start]
    pk = _locate_syncs(track, p0 + kk * Te, mode, offset)
    if len(kk) >= 4:
        Te, p0 = np.polyfit(kk, pk, 1)

    # walk back to where the pulses began, re-fitting as pulses are found
    fit_k, fit_p = list(kk), list(pk)
    first = int(kk[0])
    recent = list(hit[first: first + SYNC_GAP_LINES])   # outcomes, nearest first
    k = first - 1
    while True:
        pred = p0 + k * Te
        if pred < max(0, search_from):
            break
        h, _ = sync_hits(track, [pred], mode, offset)
        recent = [bool(h[0])] + recent[: SYNC_GAP_LINES - 1]
        if np.mean(recent) < 0.5:
            break                                      # pulses have thinned out: before the picture
        if h[0]:
            first = k
            fit_k.append(k)
            fit_p.append(float(_locate_syncs(track, [pred], mode, offset)[0]))
            Te, p0 = np.polyfit(fit_k, fit_p, 1)
        k -= 1
    first_sync = p0 + first * Te
    image_start = int(round(first_sync - (mode.preamble_ms + mode.sync_offset_ms) * ms))
    return SyncMatch(mode, max(0, image_start), offset, fraction)


def sync_offset(track: FreqTrack, result: DecodeResult) -> float | None:
    """Mistuning measured from the sync pulses at their fitted positions: the
    peak of their averaged spectrum. (Averaging frequency readings instead is
    pulled toward 1900 Hz by noise; flat noise doesn't move a spectral peak.)"""
    ms = track.rate / 1000.0
    dec = track.dec
    ns = result.mode.sync_ms * ms
    k = np.arange(result.lines_received)
    starts = ((result.sync_a + result.sync_b * k + 0.15 * ns) / dec).astype(int)
    length = max(4, int(0.7 * ns / dec))
    starts = starts[(starts >= 0) & (starts + length <= len(track.zd))]
    if len(starts) < 8:
        return None
    nfft = 2048
    rd = track.rate / dec
    seg = track.zd[starts[:, None] + np.arange(length)[None, :]] * np.hanning(length)
    spec = (np.abs(np.fft.fft(seg, n=nfft, axis=1)) ** 2).mean(axis=0)
    f = np.fft.fftfreq(nfft, 1 / rd) + CENTER_HZ
    band = np.flatnonzero(np.abs(f - SYNC_HZ) <= MAX_MISTUNE_HZ + 20)
    c = band[int(np.argmax(spec[band]))]
    # a real sync tone makes a clear peak inside the range; weak or absent
    # pulses leave only noise, whose spectrum just slopes toward the band edge
    # (a short pulse's peak is broad, so compare it with the range edges)
    if c in (band[0], band[-1]) or spec[c] < 1.2 * max(spec[band[0]], spec[band[-1]]):
        return None
    y0, y1, y2 = np.log(spec[[c - 1, c, c + 1]] + 1e-30)
    den = y0 - 2 * y1 + y2
    d = 0.5 * (y0 - y2) / den if den != 0 else 0.0
    peak = f[c] + float(np.clip(d, -1, 1)) * (rd / nfft)
    return float(np.clip(peak - SYNC_HZ, -MAX_MISTUNE_HZ, MAX_MISTUNE_HZ))


def sync_presence(track: FreqTrack, result: DecodeResult) -> np.ndarray:
    """Per received line: is its sync pulse clearly there, at the fitted position?"""
    k = np.arange(result.lines_received)
    hit, _ = sync_hits(track, result.sync_a + result.sync_b * k, result.mode,
                       result.freq_offset_hz)
    return hit


def last_sync_run(hit: np.ndarray, run: int) -> int:
    """Last line that ends a run of syncs (at least half of `run` lines with a
    pulse, itself included); -1 if there's none. A stray noise reading that
    happens to look like a pulse doesn't count as the picture continuing."""
    for k in range(len(hit) - 1, -1, -1):
        if hit[k] and hit[max(0, k - run + 1): k + 1].mean() >= 0.5:
            return k
    return -1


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
