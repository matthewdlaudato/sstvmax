"""US amateur privileges for image (SSTV) transmissions, by license class.

From FCC Part 97 (97.301 privileges, 97.305 image sub-bands). This is a
helper that WARNS, not a legal authority: the frequency it checks is whatever
the user typed, and the rules can change. "Not US" turns the check off.

SSTV occupies roughly 1100-2300 Hz of audio. By convention it is sent on LSB
below 10 MHz (160, 80, 40 m) and USB above, like voice; 60 m is USB by rule.
The dial frequency is the suppressed carrier, so on USB the signal spans
dial+1.1 to dial+2.3 kHz, on LSB dial-2.3 to dial-1.1 kHz, and all of it
must fall inside a segment.
"""

from __future__ import annotations

CLASSES = ["Technician", "General", "Advanced", "Extra", "Not US"]

SIGNAL_LO_KHZ = 1.1
SIGNAL_HI_KHZ = 2.3

# (low MHz, high MHz, lowest class allowed) for phone/image segments.
# A class "covers" a segment if it ranks at or above the segment's class.
_RANK = {"Technician": 0, "General": 1, "Advanced": 2, "Extra": 3}
_SEGMENTS = [
    (1.800, 2.000, "General"),                                   # 160 m
    (3.600, 3.700, "Extra"), (3.700, 3.800, "Advanced"), (3.800, 4.000, "General"),   # 75 m
    (7.125, 7.175, "Advanced"), (7.175, 7.300, "General"),       # 40 m (Extra = Advanced here)
    (14.150, 14.175, "Extra"), (14.175, 14.225, "Advanced"), (14.225, 14.350, "General"),  # 20 m
    (18.110, 18.168, "General"),                                 # 17 m
    (21.200, 21.225, "Extra"), (21.225, 21.275, "Advanced"), (21.275, 21.450, "General"),  # 15 m
    (24.930, 24.990, "General"),                                 # 12 m
    (28.300, 28.500, "Technician"), (28.500, 29.700, "General"), # 10 m
    (50.100, 54.000, "Technician"),                              # 6 m
    (144.100, 148.000, "Technician"),                            # 2 m
    (222.000, 225.000, "Technician"),                            # 1.25 m
    (420.000, 450.000, "Technician"),                            # 70 cm
]


def sideband(dial_mhz: float | None) -> str:
    """'LSB' below 10 MHz (except 60 m), else 'USB': where SSTV operators are."""
    if dial_mhz is not None and dial_mhz < 10 and not 5.25 <= dial_mhz <= 5.45:
        return "LSB"
    return "USB"


def signal_span(dial_mhz: float) -> tuple[float, float]:
    """(low, high) MHz the SSTV signal occupies for this dial frequency."""
    if sideband(dial_mhz) == "LSB":
        return dial_mhz - SIGNAL_HI_KHZ / 1000, dial_mhz - SIGNAL_LO_KHZ / 1000
    return dial_mhz + SIGNAL_LO_KHZ / 1000, dial_mhz + SIGNAL_HI_KHZ / 1000


def _allowed_at(f_mhz: float, cls: str) -> bool:
    return any(lo <= f_mhz <= hi and _RANK[cls] >= _RANK[need] for lo, hi, need in _SEGMENTS)


def _anyone_at(f_mhz: float) -> str | None:
    """Lowest class allowed at this frequency, or None if no one sends images there."""
    best = None
    for lo, hi, need in _SEGMENTS:
        if lo <= f_mhz <= hi and (best is None or _RANK[need] < _RANK[best]):
            best = need
    return best


def can_transmit(dial_mhz: float | None, cls: str) -> tuple[bool, str]:
    """(ok, reason). Checks the whole SSTV signal, on the band's usual sideband."""
    if cls not in CLASSES or cls == "Not US":
        return True, ""
    if dial_mhz is None:
        return False, "The frequency box is empty or unreadable, so SSTVMax can't check your privileges."
    lo, hi = signal_span(dial_mhz)
    if _allowed_at(lo, cls) and _allowed_at(hi, cls) and _same_segment_run(lo, hi, cls):
        return True, ""
    need = _anyone_at(lo) or _anyone_at(hi)
    where = f"{dial_mhz:.3f} MHz"
    if need is None:
        return False, f"{where} isn't in a US phone/image segment for any license class."
    if _allowed_at(lo, cls) != _allowed_at(hi, cls):
        return False, (f"At {where} ({sideband(dial_mhz)}) the signal spans {lo:.4f}–{hi:.4f} MHz and crosses the "
                       f"edge of your {cls} privileges. Move the dial a few kHz further in.")
    return False, f"{where} needs at least a{'n' if need[0] in 'AE' else ''} {need} license for images."


def _same_segment_run(lo: float, hi: float, cls: str) -> bool:
    """True if every point between lo and hi is allowed (no gap between segments)."""
    steps = 12
    return all(_allowed_at(lo + (hi - lo) * i / steps, cls) for i in range(steps + 1))


def listen_only(dial_mhz: float | None, cls: str) -> bool:
    return dial_mhz is not None and not can_transmit(dial_mhz, cls)[0]
