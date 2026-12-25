"""The radio connection: sound devices, PTT, and guessing which ones are the radio.

PTT safety rules, because a stuck transmitter is the worst failure this app has:
- The serial port is opened only while transmitting, with RTS and DTR set LOW
  *before* it opens, then closed again. While idle, other programs (WSJT-X)
  can use the port.
- Whoever keys PTT releases it in a `finally`, and the window releases it on close.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

AUDIO_RATE = 48000

PTT_METHODS = ["RTS", "DTR", "VOX", "None"]

# Words that suggest a device is a radio's built-in USB interface.
RADIO_AUDIO_HINTS = ["usb audio codec", "usb audio device", "usb pnp sound"]
RADIO_PORT_HINTS = ["standard com", "cp210", "silicon labs", "usb serial", "ft-", "icom", "kenwood"]


# ------------------------------------------------------------------ audio

@dataclass(frozen=True)
class AudioDevice:
    index: int
    name: str
    is_input: bool

    def __str__(self):
        return self.name


def list_audio_devices() -> tuple[list[AudioDevice], list[AudioDevice]]:
    """(inputs, outputs) on the default host API only, so Windows shows each
    device once instead of once per driver type (MME, DirectSound, WASAPI...)."""
    import sounddevice as sd

    try:
        api = sd.default.hostapi
        devs = sd.query_devices()
    except Exception:
        return [], []
    ins, outs = [], []
    for i, d in enumerate(devs):
        if d["hostapi"] != api:
            continue
        if d["max_input_channels"] > 0:
            ins.append(AudioDevice(i, d["name"], True))
        if d["max_output_channels"] > 0:
            outs.append(AudioDevice(i, d["name"], False))
    return ins, outs


def _score(text: str, hints: list[str]) -> int:
    t = text.lower()
    return sum(1 for h in hints if h in t)


def guess_radio_audio(devs: list[AudioDevice]) -> AudioDevice | None:
    best = max(devs, key=lambda d: _score(d.name, RADIO_AUDIO_HINTS), default=None)
    return best if best and _score(best.name, RADIO_AUDIO_HINTS) else None


# ------------------------------------------------------------------ serial

@dataclass(frozen=True)
class SerialPort:
    device: str          # "COM5" or "/dev/cu.SLAB_USBtoUART"
    description: str

    def __str__(self):
        return f"{self.device} — {self.description}" if self.description else self.device


def list_serial_ports() -> list[SerialPort]:
    from serial.tools import list_ports

    return sorted(
        (SerialPort(p.device, p.description or "") for p in list_ports.comports()),
        key=lambda p: p.device,
    )


def guess_ptt_port(ports: list[SerialPort]) -> SerialPort | None:
    """Prefer a radio's 'Standard' COM port (Yaesu's CP2105 bridge has a Standard
    and an Enhanced port; RTS PTT lives on Standard)."""
    def score(p):
        s = _score(p.description, RADIO_PORT_HINTS)
        d = p.description.lower()
        if "standard" in d:
            s += 3
        if "enhanced" in d:
            s -= 2
        return s
    best = max(ports, key=score, default=None)
    return best if best and score(best) > 0 else None


# --------------------------------------------------------------------- PTT

class Ptt:
    """Key the transmitter by RTS or DTR on a serial port, or not at all (VOX/None)."""

    def __init__(self, method: str = "RTS", port: str | None = None):
        self.method = method
        self.port = port
        self._ser = None
        self._lock = threading.Lock()

    @property
    def needs_port(self) -> bool:
        return self.method in ("RTS", "DTR")

    @property
    def keyed(self) -> bool:
        return self._ser is not None

    def key(self) -> None:
        if not self.needs_port:
            return
        if not self.port:
            raise RuntimeError("No PTT port selected")
        import serial

        with self._lock:
            if self._ser is not None:
                return
            s = serial.Serial()
            s.port = self.port
            s.baudrate = 38400
            s.rts = False          # applied as the port opens: never key by accident
            s.dtr = False
            s.open()
            self._ser = s
            if self.method == "RTS":
                s.rts = True
            else:
                s.dtr = True

    def unkey(self) -> None:
        with self._lock:
            s, self._ser = self._ser, None
            if s is None:
                return
            try:
                s.rts = False
                s.dtr = False
            finally:
                s.close()
