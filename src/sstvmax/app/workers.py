"""Background threads: live receive (audio in -> decoder + waterfall) and transmit."""

from __future__ import annotations

import queue
import threading
import time

import numpy as np
from PySide6.QtCore import QThread, Signal

from ..dsp.live import (RX_RATE, Abandoned, Finished, LiveReceiver, Progress, StreamDecimator,
                        Unsupported)
from ..radio import AUDIO_RATE, Ptt

WATERFALL_N = 1024            # FFT size at 12 kHz: ~85 ms per row, 11.7 Hz bins
WATERFALL_MAX_HZ = 3000.0
STEP_EVERY_S = 1.0
KEEP_AUDIO_S = 300.0          # "Save audio" writes this much recent receive audio


class RxWorker(QThread):
    """Reads the input device, feeds the live decoder, and emits display data."""

    waterfall_row = Signal(object)      # np.float32 dB values, 0..3000 Hz
    level = Signal(float)               # input level, dBFS
    progress = Signal(object)           # Progress (result, started_by)
    finished_image = Signal(object)     # Finished
    unsupported = Signal(str)           # name of a mode heard but not decodable
    abandoned = Signal()                # a sync-started "picture" turned out to be noise
    recent_audio = Signal(object)       # np.ndarray at RX_RATE, after save_audio()
    status = Signal(str)
    error = Signal(str)

    def __init__(self, device_index: int | None):
        super().__init__()
        self.device_index = device_index
        self._q: queue.Queue = queue.Queue()
        self._running = True
        self.paused = False              # set while transmitting
        self._want_audio = False

    def stop(self):
        self._running = False

    def save_audio(self):
        """Ask for the last KEEP_AUDIO_S of receive audio (emitted as recent_audio)."""
        self._want_audio = True

    def _callback(self, indata, frames, t, flags):
        if not self.paused:
            self._q.put(indata[:, 0].copy())

    def run(self):
        import sounddevice as sd

        try:
            stream = sd.InputStream(device=self.device_index, channels=1,
                                    samplerate=AUDIO_RATE, blocksize=2400,
                                    dtype="float32", callback=self._callback)
            stream.start()
        except Exception as e:
            self.error.emit(f"Couldn't open the audio input: {e}")
            return

        dec = StreamDecimator(AUDIO_RATE, RX_RATE)
        rx = LiveReceiver(RX_RATE)
        wf_buf = np.zeros(0)
        window = np.hanning(WATERFALL_N)
        nbins = int(WATERFALL_MAX_HZ / (RX_RATE / WATERFALL_N))
        last_step = time.monotonic()
        was_paused = False
        recent: list[np.ndarray] = []
        recent_len = 0
        keep = int(KEEP_AUDIO_S * RX_RATE)
        try:
            while self._running:
                try:
                    chunk = self._q.get(timeout=0.2)
                except queue.Empty:
                    chunk = None
                if self.paused and not was_paused:
                    rx.reset()           # our own transmission would garble an image
                was_paused = self.paused
                if chunk is not None:
                    self.level.emit(20 * np.log10(np.sqrt(np.mean(chunk ** 2)) + 1e-9))
                    y = dec.process(chunk)
                    rx.feed(y)
                    recent.append(y.astype(np.float32))
                    recent_len += len(y)
                    while recent_len - len(recent[0]) >= keep:
                        recent_len -= len(recent.pop(0))
                    wf_buf = np.concatenate([wf_buf, y])
                    while len(wf_buf) >= WATERFALL_N:
                        seg, wf_buf = wf_buf[:WATERFALL_N], wf_buf[WATERFALL_N:]
                        spec = np.abs(np.fft.rfft(seg * window))[:nbins]
                        self.waterfall_row.emit((20 * np.log10(spec + 1e-9)).astype(np.float32))
                if self._want_audio:
                    self._want_audio = False
                    self.recent_audio.emit(np.concatenate(recent) if recent else np.zeros(0))
                if time.monotonic() - last_step >= STEP_EVERY_S:
                    last_step = time.monotonic()
                    for ev in rx.step():
                        if isinstance(ev, Progress):
                            self.progress.emit(ev)
                        elif isinstance(ev, Finished):
                            self.finished_image.emit(ev)
                        elif isinstance(ev, Unsupported):
                            self.unsupported.emit(ev.name)
                        elif isinstance(ev, Abandoned):
                            self.abandoned.emit()
        finally:
            stream.stop()
            stream.close()


class TxWorker(QThread):
    """Keys PTT, plays audio, and always releases PTT."""

    progress = Signal(float)            # 0..1
    playing = Signal(float)             # time.monotonic() when audio starts playing
    done = Signal(str)                  # "" on success, else an error message

    def __init__(self, audio: np.ndarray, device_index: int | None, ptt: Ptt, gain: float = 1.0):
        """audio at full scale (peak 1.0); gain is applied as it plays and can be
        changed while transmitting (the Level slider), like WSJT-X's Pwr slider."""
        super().__init__()
        self.audio = audio.astype(np.float32)
        self.gain = float(gain)
        self.device_index = device_index
        self.ptt = ptt
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        import sounddevice as sd

        err = ""
        try:
            self.ptt.key()
            time.sleep(0.15)                       # let the radio switch to TX
            with sd.OutputStream(device=self.device_index, channels=1,
                                 samplerate=AUDIO_RATE, dtype="float32") as out:
                block = AUDIO_RATE // 10
                n = len(self.audio)
                self.playing.emit(time.monotonic() + out.latency)
                g_prev = self.gain
                for a in range(0, n, block):
                    if self._stop:
                        break
                    chunk = self.audio[a:a + block]
                    g = self.gain
                    # ramp from the previous level so a slider move doesn't click
                    ramp = np.linspace(g_prev, g, len(chunk), dtype=np.float32)
                    out.write(chunk * ramp)
                    g_prev = g
                    self.progress.emit(min(1.0, (a + block) / n))
            time.sleep(0.1)
        except Exception as e:
            err = str(e) or type(e).__name__
        finally:
            try:
                self.ptt.unkey()
            except Exception as e:
                err = err or f"Couldn't release PTT: {e}"
        self.done.emit(err)


class QrzWorker(QThread):
    """Looks up one call on QRZ.com off the GUI thread."""

    result = Signal(str, object, str)   # call, QrzInfo or None, error message

    def __init__(self, client, call: str):
        super().__init__()
        self.client = client
        self.call = call

    def run(self):
        from ..qrz import QrzError

        try:
            self.result.emit(self.call, self.client.lookup(self.call), "")
        except QrzError as e:
            self.result.emit(self.call, None, str(e))


class QrzUploadWorker(QThread):
    """Sends one logged contact to the QRZ.com logbook off the GUI thread."""

    done = Signal(str, bool, str)       # call, success, message

    def __init__(self, book, call: str, adif: str):
        super().__init__()
        self.book = book
        self.call = call
        self.adif = adif

    def run(self):
        from ..qrz import QrzError

        try:
            self.done.emit(self.call, True, self.book.insert(self.adif))
        except QrzError as e:
            self.done.emit(self.call, False, str(e))


class CatFinder(QThread):
    """Searches for the radio's CAT connection off the GUI thread."""

    progress = Signal(str)
    found = Signal(object, list)        # CatConfig or None, notes

    def __init__(self, ports, all_ports: bool = False):
        super().__init__()
        self.ports = ports
        self.all_ports = all_ports
        self._stop = False

    def cancel(self):
        self._stop = True

    def run(self):
        from ..cat import find_cat

        cfg, notes = find_cat(self.ports, progress=self.progress.emit,
                              cancelled=lambda: self._stop, all_ports=self.all_ports)
        self.found.emit(cfg, notes)


class CatPoller(QThread):
    """Reads the radio's frequency about once a second.

    pause() closes the connection (and returns once it's closed) so PTT can use
    the same port while transmitting, as it must on radios with one COM port;
    resume() reconnects. Errors are reported once, then retried quietly."""

    freq = Signal(int)                  # Hz, whenever it changes
    status = Signal(bool, str)          # connected?, message
    tuned = Signal(bool, int, str)      # worked?, Hz asked for, mode set or error

    POLL_S = 1.0
    RETRY_S = 5.0

    def __init__(self, cfg):
        super().__init__()
        from ..cat import Rig

        self.cfg = cfg
        self.rig = Rig(cfg)
        self._stop = False
        self._paused = False
        self._io = threading.Lock()
        self.connected = False
        self._tune: tuple[int, bool] | None = None    # waiting to be sent

    def tune(self, hz: int, data_mode: bool = True):
        """Tune the radio at the next chance (now, or when connected/resumed)."""
        self._tune = (hz, data_mode)

    def stop(self):
        self._stop = True

    def pause(self):
        self._paused = True
        with self._io:
            self.rig.close()

    def resume(self):
        self._paused = False

    def run(self):
        from ..cat import CatError

        last, ok = None, None
        while not self._stop:
            wait = self.POLL_S
            if not self._paused:
                with self._io:
                    if self._paused:
                        continue
                    try:
                        report = None
                        if self._tune is not None:
                            want, data_mode = self._tune
                            try:
                                report = (True, want, self.rig.tune(want, data_mode))
                                self._tune = None
                            except CatError as e:
                                if not self.connected:      # no radio yet: keep it waiting
                                    raise
                                self._tune = None           # radio there but refused
                                report = (False, want, str(e))
                        hz = self.rig.read_hz()
                        if ok is not True:
                            ok = self.connected = True
                            self.status.emit(True, self.cfg.describe())
                        if report:
                            self.tuned.emit(*report)        # after "connected", so it shows
                        if hz != last:
                            last = hz
                            self.freq.emit(hz)
                    except CatError as e:
                        self.rig.close()
                        self.connected = False
                        if ok is not False:
                            ok = False
                            self.status.emit(False, str(e))
                        last = None
                        wait = self.RETRY_S
            end = time.monotonic() + wait
            while not self._stop and time.monotonic() < end:
                time.sleep(0.05)
        with self._io:
            self.rig.close()
