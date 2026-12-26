"""Live receive: run the decoder on audio as it streams in.

Pure NumPy (no GUI, no sound card) so it can be tested by feeding it audio.

    rx = LiveReceiver()
    rx.feed(samples_at_12k)         # as often as audio arrives
    for event in rx.step():         # about once a second
        ...                         # Progress(...) or Finished(...)
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PIL import Image
from scipy.signal import butter, sosfilt, sosfilt_zi

import math

from .decoder import (SYNC_SEARCH_MS, SYNC_WINDOW_S, DecodeResult, decode_from, demodulate, find_sync_start,
                      find_vis, last_sync_run, sync_offset, sync_presence)
from .modes import MODES, Mode, mode_by_vis, vis_name

RX_RATE = 12000

SEARCH_WINDOW_S = 4.0      # the VIS search looks at this much recent audio
IDLE_KEEP_S = 60.0         # audio kept while waiting (to recover a picture's top)
END_GAP_S = 30.0           # syncs gone this long (after being clear) = the sender stopped
QUIET_S = 3.0              # syncs gone this long: watch for the next transmission
RUN_LINES = 6              # a "run" of syncs: this many lines, at least half with a pulse
CONFIRM_LINES = 20         # a picture started from syncs is checked after this many lines...
CONFIRM_FRACTION = 0.4     # ...and dropped unless this fraction of its lines had a pulse
PRE_ROLL_S = 1.0           # audio kept before the VIS when saving a recording
END_GRACE_S = 1.0          # wait this long past the expected end before finishing


class StreamDecimator:
    """Low-pass and downsample a stream by an integer factor, chunk by chunk,
    with no glitches at chunk boundaries."""

    def __init__(self, in_rate: int, out_rate: int = RX_RATE):
        if in_rate % out_rate:
            raise ValueError(f"{in_rate} Hz is not a multiple of {out_rate} Hz")
        self.factor = in_rate // out_rate
        self.sos = butter(8, 0.8 * (out_rate / 2), fs=in_rate, output="sos")
        self.zi = sosfilt_zi(self.sos) * 0.0
        self.phase = 0

    def process(self, x: np.ndarray) -> np.ndarray:
        if self.factor == 1:
            return np.asarray(x, dtype=np.float64)
        y, self.zi = sosfilt(self.sos, np.asarray(x, dtype=np.float64), zi=self.zi)
        out = y[self.phase:: self.factor]
        self.phase = (self.phase - len(y)) % self.factor
        return out


@dataclass
class Progress:
    result: DecodeResult       # image so far (lines not yet received are black)
    started_by: str = "VIS"    # "VIS" (header heard) or "sync" (pulses only)


@dataclass
class Unsupported:
    code: int                  # a VIS was heard for a mode we can't decode yet
    name: str


@dataclass
class Abandoned:
    """A picture started from sync pulses turned out not to be one (noise)."""


@dataclass
class Finished:
    result: DecodeResult
    audio: np.ndarray          # the raw transmission (12 kHz), for saving
    rate: int
    started_by: str = "VIS"


class LiveReceiver:
    def __init__(self, rate: int = RX_RATE):
        self.rate = rate
        self.buf = np.zeros(0)
        self.base = 0              # absolute sample index of buf[0]
        self.mode: Mode | None = None
        self.vis_start = 0         # absolute
        self.image_start = 0       # absolute
        self.offset_hz = 0.0
        self.searched_to = 0       # absolute; don't find the same VIS twice
        self.started_by = "VIS"
        self.confirmed = True

    # -- input
    def feed(self, x: np.ndarray) -> None:
        self.buf = np.concatenate([self.buf, np.asarray(x, dtype=np.float64)])

    def reset(self) -> None:
        """Abandon any image in progress and go back to listening."""
        self.mode = None
        self._trim_idle()

    @property
    def receiving(self) -> bool:
        return self.mode is not None

    @property
    def now(self) -> int:
        return self.base + len(self.buf)

    # -- processing
    def step(self) -> list:
        events: list = []
        if self.mode is None:
            heard = self._search()
            if heard is not None:
                events.append(heard)
        if self.mode is not None:
            events.extend(self._decode())
        if self.mode is None:
            self._trim_idle()
        return events

    def _search(self) -> "Unsupported | None":
        start = max(self.base, self.now - int(SEARCH_WINDOW_S * self.rate), self.searched_to)
        seg = self.buf[start - self.base:]
        if len(seg) < int(1.5 * self.rate):
            return None
        vis = find_vis(demodulate(seg, self.rate))
        if vis is None:
            self._start_sync(self._find_sync(max(self.base, self.searched_to)))
            return None
        return self._start_vis(start, vis)

    def _start_vis(self, start: int, vis) -> "Unsupported | None":
        """Begin a picture at a VIS found in audio starting at absolute `start`."""
        mode = mode_by_vis(vis.code)
        self.searched_to = start + vis.image_start
        if mode is None:
            return Unsupported(vis.code, vis_name(vis.code))
        self.mode = mode
        self.vis_start = start + vis.start_bit - int(0.61 * self.rate)
        self.image_start = start + vis.image_start
        self.offset_hz = vis.freq_offset_hz
        self.started_by = "VIS"
        self.confirmed = True
        return None

    def _find_sync(self, start: int):
        """A train of sync pulses in the audio from `start`: (start, SyncMatch) or None."""
        tail = max(start, self.now - int((SYNC_WINDOW_S + 1) * self.rate))
        if find_sync_start(demodulate(self.buf[tail - self.base:], self.rate), MODES.values()) is None:
            return None
        # found: search again over all the audio from `start`, to find where it began
        m = find_sync_start(demodulate(self.buf[start - self.base:], self.rate), MODES.values())
        return None if m is None else (start, m)

    def _start_sync(self, found) -> None:
        if found is None:
            return
        start, m = found
        self.mode = m.mode
        self.image_start = start + m.image_start
        self.vis_start = self.image_start
        self.offset_hz = m.freq_offset_hz
        self.started_by = "sync"
        self.confirmed = False

    def _decode(self) -> list:
        mode = self.mode
        pre = int(0.05 * self.rate)
        s = self.image_start - pre - self.base
        seg = self.buf[max(0, s):]
        seg0 = self.base + max(0, s)                   # absolute index of seg[0]
        track = demodulate(seg, self.rate)
        result = decode_from(track, mode, self.image_start - seg0, self.offset_hz)
        if self.started_by == "sync" and self._refine_offset(track, result):
            result = decode_from(track, mode, self.image_start - seg0, self.offset_hz)
        expected_end = self.image_start + int(mode.image_ms * self.rate / 1000)

        # where this picture's syncs were last clearly present
        hit = sync_presence(track, result)
        if not self.confirmed and result.lines_received >= CONFIRM_LINES:
            if hit.mean() < CONFIRM_FRACTION:       # noise that briefly lined up
                self.mode = None
                self.searched_to = self.now
                return [Abandoned()]
            self.confirmed = True
        last = last_sync_run(hit, RUN_LINES)
        after = seg0 + int(result.sync_a + result.sync_b * (last + 1)) if last >= 0 else self.image_start
        quiet_s = (self.now - after) / self.rate
        clear_before = last >= 0 and hit[: last + 1].mean() >= 0.4

        # the next transmission may already have begun
        nxt = None
        if quiet_s >= QUIET_S and result.lines_received < mode.height:
            start = max(after, self.now - int(SEARCH_WINDOW_S * self.rate))
            vis = find_vis(demodulate(self.buf[start - self.base:], self.rate))
            if vis is not None:
                nxt = ("vis", start, vis)
            elif quiet_s >= SYNC_WINDOW_S + 1:
                found = self._find_sync(after)
                if found is not None and not self._continues(found, seg0, result):
                    nxt = ("sync", found)
        stopped = clear_before and quiet_s >= END_GAP_S

        done = (result.lines_received >= mode.height or nxt is not None or stopped
                or self.now > expected_end + int(END_GAP_S * self.rate))
        if not done:
            return [Progress(result, self.started_by)]
        cut_short = (nxt is not None or stopped or self.started_by == "sync") and last >= 0
        if cut_short and last < result.lines_received - 1:
            result = self._finish_early(result, track, seg0, last)
        end_abs = seg0 + result.end_sample
        # absolute sample positions for the saved recording
        a = max(self.base, self.vis_start - int(PRE_ROLL_S * self.rate))
        b = min(self.now, end_abs + int(0.5 * self.rate))
        audio = self.buf[a - self.base: b - self.base].copy()
        self.searched_to = max(self.searched_to, min(end_abs, after) if nxt else end_abs)
        events: list = [Finished(result, audio, self.rate, self.started_by)]
        self.mode = None
        if nxt is not None and nxt[0] == "vis":
            heard = self._start_vis(nxt[1], nxt[2])
            if heard is not None:
                events.append(heard)
        elif nxt is not None:
            self._start_sync(nxt[1])
        return events

    def _continues(self, found, seg0: int, result: DecodeResult) -> bool:
        """Is a sync train found after a quiet spell just this picture coming back?"""
        start, m = found
        if m.mode is not result.mode:
            return False
        ms = self.rate / 1000.0
        first_sync = start + m.image_start + (m.mode.preamble_ms + m.mode.sync_offset_ms) * ms
        k = (first_sync - seg0 - result.sync_a) / result.sync_b
        # the two sync measurements differ by a few ms; another picture's syncs
        # would land anywhere in the line
        return (0 <= round(k) < result.mode.height
                and abs(k - round(k)) * result.sync_b < SYNC_SEARCH_MS * ms)

    def _refine_offset(self, track, result: DecodeResult) -> bool:
        """Without a VIS leader to measure, take the tuning from the sync pulses."""
        new = sync_offset(track, result)
        if new is None:
            return False
        changed = abs(new - self.offset_hz) > 3.0
        self.offset_hz = new
        return changed

    def _finish_early(self, result: DecodeResult, track, seg0: int, last: int) -> DecodeResult:
        """The syncs stopped at line `last`. Blank what follows, and if the
        picture was started from sync pulses (so its first lines may have been
        missed), move it so it ends on its final line: Martin and Scottie
        pictures always have mode.height lines."""
        mode = result.mode
        ms = self.rate / 1000.0
        a, b = result.sync_a, result.sync_b
        shift = (mode.height - 1) - last
        if self.started_by == "sync" and shift > 0:
            a0 = a - b * shift                          # line-0 sync, seg coords
            start0 = a0 - (mode.preamble_ms + mode.sync_offset_ms) * ms * (b / (mode.line_ms * ms))
            pre = int(0.05 * self.rate)
            new_seg0 = max(self.base, int(seg0 + start0) - pre)
            track = demodulate(self.buf[new_seg0 - self.base:], self.rate)
            d = seg0 - new_seg0
            result = decode_from(track, mode, int(seg0 + start0 - new_seg0), self.offset_hz,
                                 sync_fit=(a0 + d, b, result.lines_synced))
            missing = int(np.sum(a0 + d + b * np.arange(mode.height) < 0))
            if missing:                                 # began before the audio we have
                img = np.array(result.image)
                img[:missing] = 0
                result.image = Image.fromarray(img, "RGB")
            result.start_sample += new_seg0 - seg0      # keep seg0-relative
            result.end_sample += new_seg0 - seg0
            self.vis_start = max(self.base, int(seg0 + start0))
            return result
        # blank the lines after the signal ended
        img = np.array(result.image)
        img[last + 1:] = 0
        result.image = Image.fromarray(img, "RGB")
        result.lines_received = last + 1
        result.end_sample = int(min(result.end_sample, a + b * (last + 1)))
        return result

    def _trim_idle(self) -> None:
        keep = int(IDLE_KEEP_S * self.rate)
        if len(self.buf) > keep:
            drop = len(self.buf) - keep
            self.buf = self.buf[drop:]
            self.base += drop
