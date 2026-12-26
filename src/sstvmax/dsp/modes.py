"""SSTV mode definitions.

Every mode is described as a list of *segments* that make up one scan line,
plus an optional *preamble* sent once before the first line. The encoder and
decoder both work from these tables, so adding a mode means adding a table
here, not new DSP code.

Frequencies (all analog FM SSTV modes):
    1200 Hz  sync
    1500 Hz  black  (pixel value 0)
    2300 Hz  white  (pixel value 255)
    1900 Hz  VIS leader
"""

from __future__ import annotations

from dataclasses import dataclass, field

SYNC_HZ = 1200.0
BLACK_HZ = 1500.0
WHITE_HZ = 2300.0
LEADER_HZ = 1900.0

# Colour channel indices into an RGB array.
R, G, B = 0, 1, 2


def value_to_hz(v):
    """Pixel value 0..255 -> tone frequency."""
    return BLACK_HZ + (v / 255.0) * (WHITE_HZ - BLACK_HZ)


def hz_to_value(f):
    """Tone frequency -> pixel value (float, unclipped)."""
    return (f - BLACK_HZ) / (WHITE_HZ - BLACK_HZ) * 255.0


@dataclass(frozen=True)
class Segment:
    """One piece of a scan line.

    kind is "tone" (a fixed frequency) or "scan" (one colour channel's pixels).
    """

    kind: str
    ms: float
    hz: float = 0.0          # for kind == "tone"
    channel: int = -1        # for kind == "scan": R, G or B
    is_sync: bool = False    # the tone the decoder locks onto


def tone(ms, hz, sync=False):
    return Segment("tone", ms, hz=hz, is_sync=sync)


def scan(ms, channel):
    return Segment("scan", ms, channel=channel)


@dataclass(frozen=True)
class Mode:
    name: str
    vis: int
    width: int
    height: int
    line: tuple[Segment, ...]
    preamble: tuple[Segment, ...] = field(default=())

    @property
    def line_ms(self) -> float:
        return sum(s.ms for s in self.line)

    @property
    def sync_offset_ms(self) -> float:
        """Where the line's sync pulse starts, measured from the line start."""
        t = 0.0
        for s in self.line:
            if s.is_sync:
                return t
            t += s.ms
        raise ValueError(f"{self.name} has no sync segment")

    @property
    def sync_ms(self) -> float:
        return next(s.ms for s in self.line if s.is_sync)

    @property
    def preamble_ms(self) -> float:
        return sum(s.ms for s in self.preamble)

    @property
    def image_ms(self) -> float:
        return self.preamble_ms + self.height * self.line_ms


# Martin 1 — line: sync, porch, G, sep, B, sep, R, sep  (446.446 ms)
MARTIN1 = Mode(
    name="Martin 1",
    vis=44,
    width=320,
    height=256,
    line=(
        tone(4.862, SYNC_HZ, sync=True),
        tone(0.572, BLACK_HZ),
        scan(146.432, G),
        tone(0.572, BLACK_HZ),
        scan(146.432, B),
        tone(0.572, BLACK_HZ),
        scan(146.432, R),
        tone(0.572, BLACK_HZ),
    ),
)

# Scottie 1 — a 9 ms sync is sent once before line 1; after that the sync
# sits in the middle of each line: sep, G, sep, B, sync, porch, R  (428.22 ms)
SCOTTIE1 = Mode(
    name="Scottie 1",
    vis=60,
    width=320,
    height=256,
    preamble=(tone(9.0, SYNC_HZ),),
    line=(
        tone(1.5, BLACK_HZ),
        scan(138.240, G),
        tone(1.5, BLACK_HZ),
        scan(138.240, B),
        tone(9.0, SYNC_HZ, sync=True),
        tone(1.5, BLACK_HZ),
        scan(138.240, R),
    ),
)

from dataclasses import replace as _replace


def _rescan(mode: Mode, name: str, vis: int, scan_ms: float) -> Mode:
    """The same mode family with a different colour scan time."""
    line = tuple(_replace(s, ms=scan_ms) if s.kind == "scan" else s for s in mode.line)
    return _replace(mode, name=name, vis=vis, line=line)


# Martin 2: Martin 1 timing with 73.216 ms scans (226.798 ms lines)
MARTIN2 = _rescan(MARTIN1, "Martin 2", 40, 73.216)
# Scottie 2: Scottie 1 timing with 88.064 ms scans (277.692 ms lines)
SCOTTIE2 = _rescan(SCOTTIE1, "Scottie 2", 56, 88.064)

MODES: dict[str, Mode] = {
    "martin1": MARTIN1,
    "martin2": MARTIN2,
    "scottie1": SCOTTIE1,
    "scottie2": SCOTTIE2,
}


# VIS codes of common modes, so we can say what we heard even if we can't decode it
VIS_NAMES: dict[int, str] = {
    0: "Robot 12", 4: "Robot 24", 8: "Robot 36", 12: "Robot 72",
    40: "Martin 2", 44: "Martin 1", 36: "Martin 3", 32: "Martin 4",
    56: "Scottie 2", 60: "Scottie 1", 76: "Scottie DX",
    55: "Wraase SC2-180", 63: "Wraase SC2-120", 59: "Wraase SC2-60",
    93: "PD50", 99: "PD90", 95: "PD120", 98: "PD160", 96: "PD180", 97: "PD240", 94: "PD290",
    113: "Pasokon P3", 114: "Pasokon P5", 115: "Pasokon P7",
}


def vis_name(code: int) -> str:
    return VIS_NAMES.get(code, f"unknown mode (VIS {code})")


def mode_by_vis(code: int) -> Mode | None:
    for m in MODES.values():
        if m.vis == code:
            return m
    return None
