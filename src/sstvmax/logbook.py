"""Contact log, written as an ADIF (.adi) file that QRZ, HAMRS, LoTW tools etc. import."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import __version__

# (low MHz, high MHz, ADIF band) for the amateur bands
BANDS = [
    (1.8, 2.0, "160m"), (3.5, 4.0, "80m"), (5.06, 5.45, "60m"), (7.0, 7.3, "40m"),
    (10.1, 10.15, "30m"), (14.0, 14.35, "20m"), (18.068, 18.168, "17m"),
    (21.0, 21.45, "15m"), (24.89, 24.99, "12m"), (28.0, 29.7, "10m"),
    (50.0, 54.0, "6m"), (144.0, 148.0, "2m"), (420.0, 450.0, "70cm"),
]


def band_for(freq_mhz: float | None) -> str:
    if freq_mhz is None:
        return ""
    for lo, hi, name in BANDS:
        if lo <= freq_mhz <= hi:
            return name
    return ""


def parse_mhz(text: str) -> float | None:
    """'14.230', '14.230 MHz', '14230' (kHz) -> 14.23"""
    t = text.lower().replace("mhz", "").replace(",", ".").strip()
    try:
        v = float(t.split()[0])
    except (ValueError, IndexError):
        return None
    return v / 1000.0 if v > 1000 else v


@dataclass
class Qso:
    call: str
    time_on: datetime
    time_off: datetime
    freq_mhz: float | None
    sstv_mode: str              # e.g. "Martin 1" (kept in the comment; ADIF MODE is SSTV)
    rst_sent: str = "595"
    rst_rcvd: str = "595"
    my_call: str = ""
    my_grid: str = ""
    comment: str = ""
    name: str = ""              # from QRZ, when looked up
    qth: str = ""
    grid: str = ""
    tx_pwr: str = ""            # watts, e.g. "50"


def _field(name: str, value) -> str:
    v = "" if value is None else str(value)
    return f"<{name}:{len(v.encode('utf-8'))}>{v} " if v else ""


def adif_record(q: Qso) -> str:
    on = q.time_on.astimezone(timezone.utc)
    off = q.time_off.astimezone(timezone.utc)
    comment = " ".join(x for x in (q.sstv_mode, q.comment) if x)
    return "".join([
        _field("CALL", q.call.upper()),
        _field("QSO_DATE", on.strftime("%Y%m%d")),
        _field("TIME_ON", on.strftime("%H%M%S")),
        _field("QSO_DATE_OFF", off.strftime("%Y%m%d")),
        _field("TIME_OFF", off.strftime("%H%M%S")),
        _field("BAND", band_for(q.freq_mhz)),
        _field("FREQ", f"{q.freq_mhz:.6f}".rstrip("0").rstrip(".") if q.freq_mhz else ""),
        _field("MODE", "SSTV"),
        _field("RST_SENT", q.rst_sent),
        _field("RST_RCVD", q.rst_rcvd),
        _field("TX_PWR", q.tx_pwr),
        _field("NAME", q.name),
        _field("QTH", q.qth),
        _field("GRIDSQUARE", q.grid),
        _field("STATION_CALLSIGN", q.my_call.upper()),
        _field("MY_GRIDSQUARE", q.my_grid),
        _field("COMMENT", comment),
    ]) + "<EOR>\n"


def adif_header() -> str:
    now = datetime.now(timezone.utc).strftime("%Y%m%d %H%M%S")
    return (f"SSTVMax log\n"
            + _field("ADIF_VER", "3.1.4") + "\n"
            + _field("PROGRAMID", "SSTVMax") + "\n"
            + _field("PROGRAMVERSION", __version__) + "\n"
            + _field("CREATED_TIMESTAMP", now) + "\n"
            + "<EOH>\n")


def append_qso(path: Path, q: Qso) -> None:
    """Append one contact, writing the ADIF header first if the file is new."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists() or path.stat().st_size == 0
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        if new:
            f.write(adif_header())
        f.write(adif_record(q))
