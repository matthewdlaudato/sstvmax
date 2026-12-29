"""CAT: read the radio's frequency, so the Freq box follows the VFO, and tune it.

Reading is questions only (what's your frequency, who are you). Tuning (Rig.tune)
sets the VFO frequency and the operating mode for SSTV (DATA-U on Yaesu, USB-D
on Icom, PKTUSB through rigctld; the LSB versions below 10 MHz), the same as turning the dial or pressing a mode
button. No menu setting is ever changed, so other programs' setups (WSJT-X,
fldigi) are untouched. It talks to the radio one of four ways:

- "text": the semicolon protocol of current Yaesu (FT-710, FT-991, FTDX10/101),
  Kenwood, Elecraft and Flex radios: "FA;" -> "FA014230000;".
- "civ":  Icom CI-V (binary frames, a per-model address).
- "yaesu5": the 5-byte binary protocol of older Yaesu (FT-817/857/897). Never
  probed automatically: those radios treat any 5 bytes as a command.
- "rigctld" / "flrig": a program already holding the radio (Hamlib's rigctld,
  or flrig), shared over the network, so SSTVMax can run beside WSJT-X.

Serial ports are opened with RTS and DTR held low (as for PTT), because on some
radios and interfaces those lines key the transmitter. Exception: a Yaesu
"Enhanced COM Port" (CAT only; keying is on the Standard port) is also tried
with RTS high, which some Yaesu "CAT RTS" settings require.
"""

from __future__ import annotations

import json
import re
import socket
import time
import urllib.request
import xmlrpc.client
from dataclasses import asdict, dataclass

from .license import sideband

TEXT_BAUDS = [38400, 4800, 9600, 19200, 115200]
CIV_BAUDS = [19200, 9600, 115200, 4800]
YAESU5_BAUDS = [4800, 9600, 38400]
RIGCTLD_PORT = 4532
FLRIG_PORT = 12345
REPLY_S = 0.3                  # how long to wait for an answer to a probe

# Radio model by the text protocol's "ID;" answer (Yaesu: 4 digits, Kenwood and
# Elecraft: 3). Only for display; an unknown ID is shown as a number.
TEXT_IDS = {
    "0800": "Yaesu FT-710", "0670": "Yaesu FT-991A", "0570": "Yaesu FT-991",
    "0650": "Yaesu FT-891", "0761": "Yaesu FTDX10", "0681": "Yaesu FTDX101D",
    "0682": "Yaesu FTDX101MP", "0460": "Yaesu FTDX3000", "0583": "Yaesu FTDX1200",
    "019": "Kenwood TS-2000", "020": "Kenwood TS-480", "021": "Kenwood TS-590S",
    "023": "Kenwood TS-590SG", "024": "Kenwood TS-890S", "017": "Elecraft K3/K4",
}

# Factory CI-V addresses (owners can change them; any reply tells us the real one)
CIV_ADDRESSES = {
    0x94: "IC-7300", 0xA4: "IC-705", 0xA2: "IC-9700", 0x98: "IC-7610", 0x88: "IC-7100",
    0xAC: "IC-905", 0x8E: "IC-7851", 0x7A: "IC-7600", 0x80: "IC-7410", 0x7C: "IC-9100",
    0x76: "IC-7200", 0x70: "IC-7000", 0x74: "IC-7700", 0x6E: "IC-756PROIII",
    0x66: "IC-746PRO", 0x5E: "IC-718", 0x58: "IC-706MkIIG", 0x96: "IC-R8600",
}
CIV_CONTROLLER = 0xE0

PORT_SKIP_HINTS = ["bluetooth"]          # opening these can hang for many seconds


class CatError(Exception):
    """No answer, a port in use, or a connection refused."""


@dataclass
class CatConfig:
    kind: str = "off"           # off | serial | rigctld | flrig
    protocol: str = ""          # for serial: text | civ | yaesu5
    port: str = ""
    baud: int = 0
    civ_addr: int = 0
    rts: bool = False           # hold RTS high while connected
    host: str = "127.0.0.1"
    tcp_port: int = 0
    name: str = ""              # what answered, for display
    tune: bool = True           # tune the radio at start and when a frequency is picked

    @property
    def on(self) -> bool:
        return self.kind != "off"

    def describe(self) -> str:
        who = self.name or "radio"
        if self.kind == "serial":
            return f"{who} on {self.port} at {self.baud} baud"
        if self.kind in ("rigctld", "flrig"):
            return f"{who} via {self.kind} ({self.host}:{self.tcp_port})"
        return "off"

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, text: str | None) -> "CatConfig":
        try:
            d = json.loads(text or "")
            return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})
        except (ValueError, TypeError):
            return cls()


# ------------------------------------------------------------------ parsing

_FA = re.compile(rb"FA(\d{8,11});")
_MD = re.compile(rb"MD0([0-9A-F]);")
YAESU_DATA_U = "C"             # MD0C; on FT-710/991/891, FTDX10/101/3000
YAESU_DATA_L = "8"             # MD08
_ID = re.compile(rb"ID(\d{3,4});")


def mhz_text(hz: int) -> str:
    """14230000 -> '14.230', 7171500 -> '7.1715' (at least 3 decimals)."""
    text = f"{hz / 1e6:.6f}".rstrip("0")
    return text if len(text.split(".")[1]) >= 3 else f"{hz / 1e6:.3f}"


def parse_text_freq(buf: bytes) -> int | None:
    m = _FA.findall(buf)
    return int(m[-1]) if m else None


def parse_text_id(buf: bytes) -> str | None:
    m = _ID.findall(buf)
    return m[-1].decode() if m else None


def text_name(radio_id: str | None) -> str:
    if not radio_id:
        return "Yaesu/Kenwood-type radio"
    return TEXT_IDS.get(radio_id, f"radio ID {radio_id}")


def bcd_le(data: bytes) -> int:
    """Icom frequency: BCD, least significant byte first."""
    f, mult = 0, 1
    for b in data:
        f += ((b >> 4) * 10 + (b & 0x0F)) * mult
        mult *= 100
    return f


def civ_frame(addr: int, cmd: int, data: bytes = b"") -> bytes:
    return bytes([0xFE, 0xFE, addr, CIV_CONTROLLER, cmd]) + data + b"\xFD"


def parse_civ_freq(buf: bytes) -> tuple[int, int] | None:
    """Find a frequency reply to us in buf -> (radio address, Hz). Ignores the
    echo of our own requests (CI-V over USB can echo) and other traffic. A
    transceive broadcast (command 00, sent when the VFO turns) counts too."""
    for frame in re.findall(rb"\xFE\xFE(.+?)\xFD", buf, flags=re.S):
        if len(frame) < 3:
            continue
        dest, src, cmd, data = frame[0], frame[1], frame[2], frame[3:]
        if cmd not in (0x00, 0x03) or dest not in (CIV_CONTROLLER, 0x00) or src == CIV_CONTROLLER:
            continue
        if len(data) in (4, 5) and all((b >> 4) < 10 and (b & 15) < 10 for b in data):
            return src, bcd_le(data)
    return None


def parse_yaesu5_freq(data: bytes) -> int | None:
    """FT-817/857/897 'read frequency' reply: 4 BCD bytes (10 Hz units) + mode."""
    if len(data) < 5:
        return None
    digits = data[:4].hex()
    return int(digits) * 10 if digits.isdigit() else None


def civ_name(addr: int) -> str:
    model = CIV_ADDRESSES.get(addr)
    return f"Icom {model}" if model else f"Icom radio (CI-V {addr:02X}h)"


# ------------------------------------------------------------------ serial

def open_serial(port: str, baud: int, rts: bool = False):
    """Open a port for CAT: 8 data bits, no parity, 2 stop bits (a radio set for
    1 still reads 2 fine, so this suits either), RTS/DTR low unless asked."""
    import serial

    s = serial.Serial()
    s.port = port
    s.baudrate = baud
    s.bytesize = 8
    s.parity = "N"
    s.stopbits = 2
    s.timeout = 0.05
    s.write_timeout = 1.0
    s.rts = rts              # applied as the port opens
    s.dtr = False
    try:
        s.open()
    except Exception as e:
        raise CatError(_port_error(port, e)) from e
    return s


def _port_error(port: str, e: Exception) -> str:
    t = str(e).lower()
    if "access" in t or "denied" in t or "busy" in t or "permission" in t:
        return f"{port} is in use by another program (WSJT-X? fldigi?)"
    return f"Couldn't open {port}: {e}"


def _exchange(ser, request: bytes, done, wait: float | None = None) -> bytes:
    """Send request, collect bytes until done(buf) or the wait runs out."""
    wait = REPLY_S if wait is None else wait
    try:
        ser.reset_input_buffer()
        ser.write(request)
    except Exception as e:
        raise CatError(f"Lost the radio connection: {e}") from e
    buf = b""
    end = time.monotonic() + wait
    while time.monotonic() < end:
        try:
            chunk = ser.read(256)
        except Exception as e:
            raise CatError(f"Lost the radio connection: {e}") from e
        if chunk:
            buf += chunk
            if done(buf):
                break
    return buf


def text_read(ser) -> int | None:
    return parse_text_freq(_exchange(ser, b"FA;", lambda b: _FA.search(b) is not None))


def text_width(ser) -> int | None:
    """Digits in the radio's FA answer: 9 for Yaesu, 11 for Kenwood/Elecraft/Flex."""
    m = _FA.findall(_exchange(ser, b"FA;", lambda b: _FA.search(b) is not None))
    return len(m[-1]) if m else None


def _send(ser, data: bytes) -> None:
    try:
        ser.reset_input_buffer()
        ser.write(data)
    except Exception as e:
        raise CatError(f"Lost the radio connection: {e}") from e


# Each *_tune returns (mode now, mode before): ("", None) when only the frequency
# is set, before = None when the mode was right already.

def text_tune(ser, hz: int, data_mode: bool, lsb: bool = False) -> tuple[str, str | None]:
    width = text_width(ser)
    if width is None:
        raise CatError("No answer from the radio")
    _send(ser, b"FA%0*d;" % (width, hz))
    if width != 9 or not data_mode:
        return "", None           # Kenwood/Elecraft data modes differ: frequency only
    want, name = (YAESU_DATA_L, "DATA-L") if lsb else (YAESU_DATA_U, "DATA-U")
    m = _MD.findall(_exchange(ser, b"MD0;", lambda b: _MD.search(b) is not None))
    if m and m[-1].decode() == want:
        return name, None
    _send(ser, b"MD0" + want.encode() + b";")
    return name, (_YAESU_MODES.get(m[-1].decode(), "?") if m else "?")


_YAESU_MODES = {"1": "LSB", "2": "USB", "3": "CW-U", "4": "FM", "5": "AM", "6": "RTTY-L",
                "7": "CW-L", "8": "DATA-L", "9": "RTTY-U", "A": "DATA-FM", "B": "FM-N",
                "C": "DATA-U", "D": "AM-N", "E": "PSK", "F": "DATA-FM-N"}


def text_identify(ser) -> str | None:
    return parse_text_id(_exchange(ser, b"ID;", lambda b: _ID.search(b) is not None))


def civ_read(ser, addr: int) -> tuple[int, int] | None:
    return parse_civ_freq(_exchange(ser, civ_frame(addr, 0x03),
                                    lambda b: parse_civ_freq(b) is not None))


def bcd_le_bytes(hz: int, n: int = 5) -> bytes:
    digits = f"{hz:0{2 * n}d}"
    return bytes(int(digits[i:i + 2], 16) for i in range(2 * n - 2, -2, -2))


def civ_reply(buf: bytes, addr: int, prefix: bytes) -> bytes | None:
    """Data of the radio's answer to us that starts with prefix (command and
    sub-command), or None. Skips our echoed requests."""
    for frame in re.findall(rb"\xFE\xFE(.+?)\xFD", buf, flags=re.S):
        if len(frame) >= 2 + len(prefix) and frame[0] == CIV_CONTROLLER and frame[1] == addr \
                and frame[2:2 + len(prefix)] == prefix:
            return frame[2 + len(prefix):]
    return None


def _civ_ask(ser, addr: int, cmd: bytes, data: bytes = b"", answer: bytes | None = None):
    """Send a command; return the answer's data (answer = expected prefix), or
    for set commands True (FB, OK) / False (FA, not supported) / None."""
    req = bytes([0xFE, 0xFE, addr, CIV_CONTROLLER]) + cmd + data + b"\xFD"
    if answer is not None:
        buf = _exchange(ser, req, lambda b: civ_reply(b, addr, answer) is not None)
        return civ_reply(buf, addr, answer)
    buf = _exchange(ser, req, lambda b: civ_reply(b, addr, b"\xFB") is not None
                    or civ_reply(b, addr, b"\xFA") is not None)
    if civ_reply(buf, addr, b"\xFB") is not None:
        return True
    return False if civ_reply(buf, addr, b"\xFA") is not None else None


_CIV_MODES = {0x00: "LSB", 0x01: "USB", 0x02: "AM", 0x03: "CW", 0x04: "RTTY", 0x05: "FM",
              0x06: "WFM", 0x07: "CW-R", 0x08: "RTTY-R", 0x17: "DV"}


def civ_tune(ser, addr: int, hz: int, data_mode: bool,
             lsb: bool = False) -> tuple[str, str | None]:
    if _civ_ask(ser, addr, b"\x05", bcd_le_bytes(hz)) is False:
        raise CatError("The radio refused the frequency")
    if not data_mode:
        return "", None
    code, sb = (0x00, "LSB") if lsb else (0x01, "USB")
    mode = _civ_ask(ser, addr, b"\x04", answer=b"\x04")
    before = None
    if not mode or mode[0] != code:
        _civ_ask(ser, addr, b"\x06", bytes([code]))
        before = _CIV_MODES.get(mode[0], "?") if mode else "?"
    data = _civ_ask(ser, addr, b"\x1A\x06", answer=b"\x1A\x06")
    if data is None:                                    # older radio: no data mode
        return sb, before
    if not data or data[0] == 0x00:
        _civ_ask(ser, addr, b"\x1A\x06", b"\x01\x01")  # data mode on, filter 1
        before = before or sb
    return sb + "-D", before


def yaesu5_tune(ser, hz: int) -> tuple[str, str | None]:
    _send(ser, bytes.fromhex(f"{hz // 10:08d}") + b"\x01")
    return "", None


def civ_probe(ser) -> tuple[int, int] | None:
    """Ask every factory address (and the broadcast address) at once."""
    req = b"".join(civ_frame(a, 0x03) for a in list(CIV_ADDRESSES) + [0x00])
    wait = REPLY_S + len(req) * 11 / ser.baudrate
    return parse_civ_freq(_exchange(ser, req, lambda b: parse_civ_freq(b) is not None, wait))


def yaesu5_read(ser) -> int | None:
    return parse_yaesu5_freq(_exchange(ser, b"\x00\x00\x00\x00\x03", lambda b: len(b) >= 5))


# --------------------------------------------------------------- networked

def _rigctld(host: str, port: int, cmd: str, lines: int = 1, timeout: float = 1.0) -> list[str]:
    try:
        with socket.create_connection((host, port), timeout=timeout) as s:
            s.sendall(cmd.encode() + b"\n")
            data = b""
            while data.count(b"\n") < lines and not data.startswith(b"RPRT -"):
                chunk = s.recv(256)
                if not chunk:
                    break
                data += chunk
    except OSError as e:
        raise CatError(f"No rigctld at {host}:{port}") from e
    return data.decode(errors="replace").strip().splitlines()


def rigctld_read(host: str, port: int, timeout: float = 1.0) -> int:
    got = _rigctld(host, port, "f", timeout=timeout)
    line = got[0] if got else ""
    try:
        return int(float(line))
    except ValueError as e:
        raise CatError(f"rigctld said {line or 'nothing'}") from e


def rigctld_tune(host: str, port: int, hz: int, data_mode: bool,
                 lsb: bool = False) -> tuple[str, str | None]:
    got = _rigctld(host, port, f"F {hz}")
    if not got or got[0] != "RPRT 0":
        raise CatError(f"rigctld said {got[0] if got else 'nothing'} to the frequency")
    if not data_mode:
        return "", None
    want = "PKTLSB" if lsb else "PKTUSB"
    mode = _rigctld(host, port, "m", lines=2)
    if mode and mode[0] == want:
        return want, None
    got = _rigctld(host, port, f"M {want} 0")
    if not got or got[0] != "RPRT 0":
        return "", None                         # rig without a data mode: frequency only
    return want, (mode[0] if mode else "?")


def _flrig(host: str, port: int, method: str, *args, timeout: float = 1.0):
    body = xmlrpc.client.dumps(args, method).encode()
    req = urllib.request.Request(f"http://{host}:{port}/RPC2", data=body,
                                 headers={"Content-Type": "text/xml"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            values, _ = xmlrpc.client.loads(r.read())
        return values[0] if values else None
    except (OSError, xmlrpc.client.Fault, xmlrpc.client.ResponseError) as e:
        raise CatError(f"No flrig at {host}:{port}") from e


def flrig_read(host: str, port: int, timeout: float = 1.0) -> int:
    value = _flrig(host, port, "rig.get_vfo", timeout=timeout)
    try:
        return int(float(value))
    except (TypeError, ValueError) as e:
        raise CatError(f"No flrig at {host}:{port}") from e


# flrig uses each radio's own mode names; the first of these it offers is used
FLRIG_DATA_MODES = ["DATA-U", "USB-D", "D-USB", "PKTUSB", "DIGU", "USB-DATA", "DATA-USB"]
FLRIG_DATA_L_MODES = ["DATA-L", "LSB-D", "D-LSB", "PKTLSB", "DIGL", "LSB-DATA", "DATA-LSB"]


def flrig_tune(host: str, port: int, hz: int, data_mode: bool,
               lsb: bool = False) -> tuple[str, str | None]:
    _flrig(host, port, "rig.set_vfo", float(hz))
    if not data_mode:
        return "", None
    current = _flrig(host, port, "rig.get_mode")
    names = FLRIG_DATA_L_MODES if lsb else FLRIG_DATA_MODES
    if current in names:
        return current, None
    modes = _flrig(host, port, "rig.get_modes") or []
    pick = next((m for m in names if m in modes), None)
    if pick is None:
        return "", None
    _flrig(host, port, "rig.set_mode", pick)
    return pick, str(current)


# --------------------------------------------------------------- connection

class Rig:
    """An open CAT connection. read_hz() asks for the frequency."""

    def __init__(self, cfg: CatConfig, opener=open_serial):
        self.cfg = cfg
        self._opener = opener
        self._ser = None

    def open(self) -> None:
        if self.cfg.kind == "serial" and self._ser is None:
            self._ser = self._opener(self.cfg.port, self.cfg.baud, self.cfg.rts)

    def close(self) -> None:
        s, self._ser = self._ser, None
        if s is not None:
            try:
                s.close()
            except Exception:
                pass

    def read_hz(self) -> int:
        c = self.cfg
        if c.kind == "rigctld":
            return rigctld_read(c.host, c.tcp_port or RIGCTLD_PORT)
        if c.kind == "flrig":
            return flrig_read(c.host, c.tcp_port or FLRIG_PORT)
        if c.kind != "serial":
            raise CatError("CAT is off")
        self.open()
        if c.protocol == "text":
            f = text_read(self._ser)
        elif c.protocol == "civ":
            got = civ_read(self._ser, c.civ_addr)
            f = got[1] if got else None
        elif c.protocol == "yaesu5":
            f = yaesu5_read(self._ser)
        else:
            raise CatError(f"Unknown CAT protocol {c.protocol!r}")
        if not f:
            raise CatError(f"No answer from the radio on {c.port}")
        return f

    def tune(self, hz: int, data_mode: bool = True) -> str:
        """Read where the radio is, then set the VFO to hz and, if data_mode, the
        radio's SSTV data mode (only when it isn't there already). Returns e.g.
        'DATA-U (was 14.290 MHz USB)': the mode set ('' for frequency only) and
        whatever changed."""
        before_hz = self.read_hz()            # no radio: CatError, the tune waits
        mode, before_mode = self._tune(hz, data_mode, sideband(hz / 1e6) == "LSB")
        was = []
        if before_hz != hz:
            was.append(f"{mhz_text(before_hz)} MHz")
        if before_mode:
            was.append(before_mode)
        if was:
            mode = (mode + " " if mode else "") + f"(was {' '.join(was)})"
        return mode

    def _tune(self, hz: int, data_mode: bool, lsb: bool) -> tuple[str, str | None]:
        c = self.cfg
        if c.kind == "rigctld":
            return rigctld_tune(c.host, c.tcp_port or RIGCTLD_PORT, hz, data_mode, lsb)
        if c.kind == "flrig":
            return flrig_tune(c.host, c.tcp_port or FLRIG_PORT, hz, data_mode, lsb)
        if c.kind != "serial":
            raise CatError("CAT is off")
        self.open()
        if c.protocol == "text":
            return text_tune(self._ser, hz, data_mode, lsb)
        if c.protocol == "civ":
            return civ_tune(self._ser, c.civ_addr, hz, data_mode, lsb)
        if c.protocol == "yaesu5":
            return yaesu5_tune(self._ser, hz)
        raise CatError(f"Unknown CAT protocol {c.protocol!r}")


# ------------------------------------------------------------------ finding

def order_ports(ports) -> list:
    """Most likely CAT ports first: Yaesu's Enhanced port, then radio-ish names.
    Bluetooth ports are left out (opening one can hang)."""
    def score(p):
        d = p.description.lower()
        s = 0
        if "enhanced" in d:
            s += 5
        if "standard" in d:
            s -= 1                      # Yaesu's Standard port is for PTT/keying
        for h in ("icom", "kenwood", "yaesu", "elecraft", "flex", "cp210", "silicon labs",
                  "usb serial", "ftdi", "ch340", "prolific"):
            if h in d:
                s += 1
        return -s
    return sorted((p for p in ports if not any(h in p.description.lower() for h in PORT_SKIP_HINTS)),
                  key=score)


def probe_port(port, opener=open_serial, cancelled=lambda: False) -> CatConfig | None:
    """Try the text and CI-V protocols at the usual speeds on one port."""
    enhanced = "enhanced" in port.description.lower()
    tries = [("text", b, False) for b in TEXT_BAUDS] + [("civ", b, False) for b in CIV_BAUDS]
    if enhanced:
        tries += [("text", b, True) for b in TEXT_BAUDS]
    for protocol, baud, rts in tries:
        if cancelled():
            return None
        ser = opener(port.device, baud, rts)      # CatError if busy: caller reports it
        try:
            if protocol == "text":
                f = text_read(ser)
                if f:
                    name = text_name(text_identify(ser))
                    return CatConfig("serial", "text", port.device, baud, 0, rts, name=name)
            else:
                got = civ_probe(ser)
                if got:
                    addr, _ = got
                    return CatConfig("serial", "civ", port.device, baud, addr, rts,
                                     name=civ_name(addr))
        finally:
            ser.close()
    return None


RADIO_PORT_HINTS = ["enhanced com", "cp210", "silicon labs", "icom", "ic-", "kenwood",
                    "yaesu", "elecraft", "flex"]


def looks_like_radio_port(port) -> bool:
    """A radio's built-in USB port (Yaesu, Icom and Kenwood use Silicon Labs
    CP210x bridges). Generic USB-serial cables (FTDI, CH340, Prolific) are left
    to an explicit search: an FT-817/857/897 on one reads any 5 bytes as a
    command, and the probes would be sent to it at wrong speeds as noise."""
    d = port.description.lower()
    return any(h in d for h in RADIO_PORT_HINTS)


def find_cat(ports, opener=open_serial, progress=lambda msg: None,
             cancelled=lambda: False, rigctld_port=RIGCTLD_PORT, flrig_port=FLRIG_PORT,
             all_ports: bool = False) -> tuple[CatConfig | None, list[str]]:
    """Look for the radio: rigctld or flrig on this PC first (they share the
    radio with other programs), then serial ports: radio-like ones only, unless
    all_ports. Returns the config found (or None) and notes about ports that
    couldn't be tried."""
    notes: list[str] = []
    progress("Looking for rigctld / flrig…")
    for kind, port, read in (("rigctld", rigctld_port, rigctld_read),
                             ("flrig", flrig_port, flrig_read)):
        try:
            read("127.0.0.1", port, timeout=0.5)
            return CatConfig(kind, host="127.0.0.1", tcp_port=port, name="radio"), notes
        except CatError:
            pass
    for p in order_ports(ports):
        if not all_ports and not looks_like_radio_port(p):
            continue
        if cancelled():
            break
        progress(f"Trying {p.device}…")
        try:
            found = probe_port(p, opener, cancelled)
        except CatError as e:
            notes.append(str(e))
            continue
        if found:
            return found, notes
    return None, notes
