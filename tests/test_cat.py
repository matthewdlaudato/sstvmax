"""CAT: protocol parsing and the radio search, against simulated radios."""

import socket
import threading
from xmlrpc.server import SimpleXMLRPCServer

import pytest

from sstvmax.cat import (CatConfig, CatError, Rig, bcd_le, civ_frame, find_cat, flrig_read,
                         looks_like_radio_port, order_ports, parse_civ_freq, parse_text_freq,
                         parse_text_id, parse_yaesu5_freq, rigctld_read)
from sstvmax.radio import SerialPort


@pytest.fixture(autouse=True)
def quick_replies(monkeypatch):
    monkeypatch.setattr("sstvmax.cat.REPLY_S", 0.02)      # simulated radios answer at once


def test_text_parsing():
    assert parse_text_freq(b"FA014230000;") == 14_230_000            # Yaesu: 9 digits
    assert parse_text_freq(b"FA00014230000;") == 14_230_000          # Kenwood/Elecraft: 11
    assert parse_text_freq(b"IF00014230000...;FA007171000;") == 7_171_000
    assert parse_text_freq(b"?;") is None
    assert parse_text_id(b"ID0800;") == "0800"


def test_civ_parsing():
    assert bcd_le(bytes([0x00, 0x00, 0x23, 0x14, 0x00])) == 14_230_000
    reply = bytes([0xFE, 0xFE, 0xE0, 0x94, 0x03, 0x00, 0x00, 0x23, 0x14, 0x00, 0xFD])
    echo = civ_frame(0x94, 0x03)                                       # our own request echoed
    assert parse_civ_freq(echo + reply) == (0x94, 14_230_000)
    assert parse_civ_freq(echo) is None
    # a transceive broadcast when the VFO turns
    bcast = bytes([0xFE, 0xFE, 0x00, 0xA4, 0x00, 0x00, 0x10, 0x17, 0x07, 0x00, 0xFD])
    assert parse_civ_freq(bcast) == (0xA4, 7_171_000)


def test_yaesu5_parsing():
    assert parse_yaesu5_freq(bytes([0x01, 0x42, 0x30, 0x00, 0x01])) == 14_230_000
    assert parse_yaesu5_freq(b"\x01\x42") is None


def test_config_round_trip():
    c = CatConfig("serial", "civ", "COM4", 19200, 0x94, name="Icom IC-7300")
    assert CatConfig.from_json(c.to_json()) == c
    assert CatConfig.from_json("garbage").kind == "off"
    assert "COM4 at 19200" in c.describe()


# ------------------------------------------------------------ simulated radios

class FakeRadio:
    def __init__(self, protocol, baud, hz=14_230_000, addr=0x94, radio_id="0800",
                 needs_rts=False, echo=False):
        self.protocol, self.baud, self.hz, self.addr = protocol, baud, hz, addr
        self.radio_id, self.needs_rts, self.echo = radio_id, needs_rts, echo
        self.received = b""

    def answer(self, data: bytes, baud: int, rts: bool) -> bytes:
        self.received += data
        if baud != self.baud or (self.needs_rts and not rts):
            return b""
        if self.protocol == "text":
            out = b""
            if b"FA;" in data:
                out += b"FA%09d;" % self.hz
            if b"ID;" in data:
                out += b"ID" + self.radio_id.encode() + b";"
            return out
        if self.protocol == "civ":
            out = data if self.echo else b""
            if civ_frame(self.addr, 0x03) in data:
                digits = f"{self.hz:010d}"
                bcd = bytes(int(digits[i:i + 2], 16) for i in range(8, -1, -2))
                out += bytes([0xFE, 0xFE, 0xE0, self.addr, 0x03]) + bcd + b"\xFD"
            return out
        return b""


class FakeSerial:
    def __init__(self, radio, baud, rts):
        self.radio, self.baudrate, self.rts = radio, baud, rts
        self.buf = b""
        self.closed = False

    def reset_input_buffer(self):
        self.buf = b""

    def write(self, data):
        if self.radio is not None:
            self.buf += self.radio.answer(data, self.baudrate, self.rts)

    def read(self, n):
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def close(self):
        self.closed = True


def opener_for(radios: dict, busy=()):
    opened = []

    def opener(port, baud, rts):
        if port in busy:
            raise CatError(f"{port} is in use by another program (WSJT-X? fldigi?)")
        s = FakeSerial(radios.get(port), baud, rts)
        opened.append((port, baud, rts, s))
        return s
    opener.opened = opened
    return opener


FT710_PORTS = [
    SerialPort("COM3", "Communications Port"),
    SerialPort("COM6", "Silicon Labs Dual CP2105 USB to UART Bridge: Standard COM Port"),
    SerialPort("COM7", "Silicon Labs Dual CP2105 USB to UART Bridge: Enhanced COM Port"),
    SerialPort("COM9", "Standard Serial over Bluetooth link"),
]

NO_NET = dict(rigctld_port=1, flrig_port=1)     # nothing listens on port 1


def test_ports_ordered_enhanced_first_and_bluetooth_skipped():
    names = [p.device for p in order_ports(FT710_PORTS)]
    assert names[0] == "COM7" and "COM9" not in names


def test_finds_yaesu_on_enhanced_port():
    op = opener_for({"COM7": FakeRadio("text", 38400)})
    cfg, notes = find_cat(FT710_PORTS, opener=op, **NO_NET)
    assert (cfg.kind, cfg.protocol, cfg.port, cfg.baud) == ("serial", "text", "COM7", 38400)
    assert cfg.name == "Yaesu FT-710" and not cfg.rts
    assert all(not rts for _, _, rts, _ in op.opened)          # never raised RTS needlessly
    assert all(s.closed for *_, s in op.opened)
    assert Rig(cfg, opener=op).read_hz() == 14_230_000


def test_finds_yaesu_at_other_speed_and_with_rts():
    op = opener_for({"COM7": FakeRadio("text", 4800, needs_rts=True)})
    cfg, _ = find_cat(FT710_PORTS, opener=op, **NO_NET)
    assert cfg.baud == 4800 and cfg.rts


def test_rts_never_raised_on_a_port_that_is_not_yaesu_enhanced():
    ports = [SerialPort("COM4", "Silicon Labs CP210x USB to UART Bridge")]
    op = opener_for({"COM4": FakeRadio("text", 9600, needs_rts=True)})
    cfg, _ = find_cat(ports, opener=op, **NO_NET)
    assert cfg is None
    assert all(not rts for _, _, rts, _ in op.opened)


@pytest.mark.parametrize("echo", [False, True])
def test_finds_icom_and_its_address(echo):
    ports = [SerialPort("COM4", "Silicon Labs CP210x USB to UART Bridge")]
    op = opener_for({"COM4": FakeRadio("civ", 19200, hz=7_171_000, addr=0x94, echo=echo)})
    cfg, _ = find_cat(ports, opener=op, **NO_NET)
    assert (cfg.protocol, cfg.baud, cfg.civ_addr) == ("civ", 19200, 0x94)
    assert cfg.name == "Icom IC-7300"
    assert Rig(cfg, opener=op).read_hz() == 7_171_000


def test_busy_port_is_reported_and_others_still_tried():
    ports = [SerialPort("COM4", "Silicon Labs CP210x USB to UART Bridge"),
             SerialPort("COM5", "Silicon Labs CP210x USB to UART Bridge")]
    op = opener_for({"COM5": FakeRadio("text", 38400, radio_id="023")}, busy=("COM4",))
    cfg, notes = find_cat(ports, opener=op, **NO_NET)
    assert cfg.port == "COM5" and cfg.name == "Kenwood TS-590SG"
    assert any("COM4 is in use" in n for n in notes)


def test_generic_usb_serial_only_searched_when_asked():
    """An FT-817 on an FTDI cable must not get probes unless the user searches all."""
    ports = [SerialPort("COM8", "USB Serial Port (FTDI)")]
    assert not looks_like_radio_port(ports[0])
    radio = FakeRadio("text", 38400)
    op = opener_for({"COM8": radio})
    cfg, _ = find_cat(ports, opener=op, **NO_NET)
    assert cfg is None and op.opened == [] and radio.received == b""
    cfg, _ = find_cat(ports, opener=op, all_ports=True, **NO_NET)
    assert cfg.port == "COM8"


def test_no_radio():
    op = opener_for({})
    cfg, notes = find_cat(FT710_PORTS, opener=op, **NO_NET)
    assert cfg is None and notes == []


def test_rig_reports_no_answer():
    op = opener_for({})
    with pytest.raises(CatError, match="No answer"):
        Rig(CatConfig("serial", "text", "COM7", 38400), opener=op).read_hz()


# ------------------------------------------------------------ rigctld / flrig

def _rigctld_server(reply: bytes):
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen()

    def serve():
        while True:
            try:
                c, _ = srv.accept()
            except OSError:
                return
            with c:
                if c.recv(64).startswith(b"f"):
                    c.sendall(reply)
    threading.Thread(target=serve, daemon=True).start()
    return srv


def test_rigctld():
    srv = _rigctld_server(b"14230000\n")
    try:
        port = srv.getsockname()[1]
        assert rigctld_read("127.0.0.1", port) == 14_230_000
        cfg, _ = find_cat([], rigctld_port=port, flrig_port=1)
        assert cfg.kind == "rigctld" and cfg.tcp_port == port
    finally:
        srv.close()
    with pytest.raises(CatError):
        rigctld_read("127.0.0.1", 1, timeout=0.2)


def test_flrig():
    srv = SimpleXMLRPCServer(("127.0.0.1", 0), logRequests=False)
    srv.register_function(lambda: "7171000", "rig.get_vfo")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        port = srv.server_address[1]
        assert flrig_read("127.0.0.1", port) == 7_171_000
        cfg, _ = find_cat([], rigctld_port=1, flrig_port=port)
        assert cfg.kind == "flrig"
        assert Rig(cfg).read_hz() == 7_171_000
    finally:
        srv.shutdown()
