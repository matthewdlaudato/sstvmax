"""CAT: protocol parsing and the radio search, against simulated radios."""

import socket
import threading
from xmlrpc.server import SimpleXMLRPCServer

import pytest

from sstvmax.cat import (CatConfig, CatError, Rig, bcd_le, civ_frame, find_cat, flrig_read,
                         looks_like_radio_port, order_ports, parse_civ_freq, parse_text_freq,
                         parse_text_id, parse_yaesu5_freq, rigctld_read)
import re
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
                 needs_rts=False, echo=False, width=9, mode="2", civ_mode=0x00, civ_data=0,
                 has_data_cmd=True):
        self.protocol, self.baud, self.hz, self.addr = protocol, baud, hz, addr
        self.radio_id, self.needs_rts, self.echo = radio_id, needs_rts, echo
        self.width, self.mode = width, mode                   # text: FA digits, MD0 code
        self.civ_mode, self.civ_data, self.has_data_cmd = civ_mode, civ_data, has_data_cmd
        self.received = b""
        self.sets = []                                        # what changed, in order

    def _civ(self, cmd: bytes, data: bytes) -> bytes:
        head = bytes([0xFE, 0xFE, 0xE0, self.addr])
        ok, ng = head + b"\xFB\xFD", head + b"\xFA\xFD"
        if cmd == b"\x03":
            digits = f"{self.hz:010d}"
            return head + b"\x03" + bytes(int(digits[i:i + 2], 16) for i in range(8, -1, -2)) + b"\xFD"
        if cmd == b"\x05":
            self.hz = bcd_le(data)
            self.sets.append(("freq", self.hz))
            return ok
        if cmd == b"\x04":
            return head + b"\x04" + bytes([self.civ_mode, 0x01]) + b"\xFD"
        if cmd == b"\x06":
            self.civ_mode = data[0]
            self.sets.append(("mode", data[0]))
            return ok
        if cmd == b"\x1a\x06":
            if not self.has_data_cmd:
                return ng
            if data:
                self.civ_data = data[0]
                self.sets.append(("data", data[0]))
                return ok
            return head + b"\x1A\x06" + bytes([self.civ_data, 0x01]) + b"\xFD"
        return ng

    def answer(self, data: bytes, baud: int, rts: bool) -> bytes:
        self.received += data
        if baud != self.baud or (self.needs_rts and not rts):
            return b""
        if self.protocol == "text":
            out = b""
            if b"FA;" in data:
                out += b"FA%0*d;" % (self.width, self.hz)
            m = re.fullmatch(rb"FA(\d+);", data)
            if m:
                assert len(m.group(1)) == self.width, "wrong number of digits"
                self.hz = int(m.group(1))
                self.sets.append(("freq", self.hz))
            if data == b"MD0;":
                out += b"MD0" + self.mode.encode() + b";"
            m = re.fullmatch(rb"MD0([0-9A-F]);", data)
            if m:
                self.mode = m.group(1).decode()
                self.sets.append(("mode", self.mode))
            if b"ID;" in data:
                out += b"ID" + self.radio_id.encode() + b";"
            return out
        if self.protocol == "civ":
            out = data if self.echo else b""
            for frame in re.findall(rb"\xFE\xFE(.+?)\xFD", data, flags=re.S):
                if frame[0] != self.addr:
                    continue
                body = frame[2:]
                cmd = body[:2] if body[:1] == b"\x1a" else body[:1]
                out += self._civ(cmd, body[len(cmd):])
            return out
        if self.protocol == "yaesu5" and len(data) == 5 and data[4] == 0x01:
            self.hz = int(data[:4].hex()) * 10
            self.sets.append(("freq", self.hz))
        if self.protocol == "yaesu5" and data == b"\x00\x00\x00\x00\x03":
            return bytes.fromhex(f"{self.hz // 10:08d}") + b"\x01"     # freq + mode byte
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


# ------------------------------------------------------------ tuning

def _rig(radio, protocol, **kw):
    op = opener_for({"COM7": radio})
    return Rig(CatConfig("serial", protocol, "COM7", radio.baud, **kw), opener=op)


def test_yaesu_tune_sets_frequency_and_data_u():
    radio = FakeRadio("text", 38400, mode="1")                    # was on LSB
    msg = _rig(radio, "text").tune(14_233_000)                   # radio at 14.230
    assert radio.sets == [("freq", 14_233_000), ("mode", "C")]
    assert msg == "DATA-U (was 14.230 MHz LSB)"


def test_yaesu_already_in_data_u_mode_is_left_alone():
    radio = FakeRadio("text", 38400, mode="C")
    assert _rig(radio, "text").tune(14_230_000) == "DATA-U"
    assert radio.sets == [("freq", 14_230_000)]


def test_kenwood_gets_frequency_only_with_eleven_digits():
    radio = FakeRadio("text", 38400, width=11, radio_id="023")
    assert _rig(radio, "text").tune(7_171_000) == "(was 14.230 MHz)"
    assert radio.sets == [("freq", 7_171_000)] and b"MD" not in radio.received


@pytest.mark.parametrize("echo", [False, True])
def test_icom_tune_sets_usb_and_data_mode(echo):
    radio = FakeRadio("civ", 19200, addr=0x94, civ_mode=0x00, echo=echo)   # was LSB
    msg = _rig(radio, "civ", civ_addr=0x94).tune(14_230_000)
    assert radio.sets == [("freq", 14_230_000), ("mode", 0x01), ("data", 0x01)]
    assert msg == "USB-D (was LSB)"                       # same frequency: not mentioned
    assert _rig(radio, "civ", civ_addr=0x94).tune(14_233_000) == "USB-D (was 14.230 MHz)"
    assert radio.sets[-1] == ("freq", 14_233_000)


def test_older_icom_without_data_mode_gets_usb():
    radio = FakeRadio("civ", 19200, addr=0x58, civ_mode=0x01, has_data_cmd=False)
    assert _rig(radio, "civ", civ_addr=0x58).tune(14_230_000) == "USB"   # nothing changed
    assert radio.sets == [("freq", 14_230_000)]


def test_old_yaesu_frequency_only():
    radio = FakeRadio("yaesu5", 4800)
    assert _rig(radio, "yaesu5").tune(14_230_000) == ""
    assert radio.sets == [("freq", 14_230_000)]


def test_icom_in_usb_without_data_mode_reports_usb():
    radio = FakeRadio("civ", 19200, addr=0x94, civ_mode=0x01, civ_data=0)
    assert _rig(radio, "civ", civ_addr=0x94).tune(14_230_000) == "USB-D (was USB)"


def test_tune_waits_when_the_radio_does_not_answer():
    op = opener_for({})
    with pytest.raises(CatError):
        Rig(CatConfig("serial", "text", "COM7", 38400), opener=op).tune(14_230_000)


def test_yaesu_below_10_mhz_gets_data_l():
    radio = FakeRadio("text", 38400, mode="2")                    # was on USB
    msg = _rig(radio, "text").tune(7_171_000)
    assert radio.sets == [("freq", 7_171_000), ("mode", "8")]
    assert msg == "DATA-L (was 14.230 MHz USB)"
    assert _rig(radio, "text").tune(3_845_000) == "DATA-L (was 7.171 MHz)"   # already DATA-L


def test_yaesu_60m_stays_usb():
    radio = FakeRadio("text", 38400, mode="1")
    _rig(radio, "text").tune(5_357_000)
    assert radio.sets[-1] == ("mode", "C")


def test_icom_below_10_mhz_gets_lsb_d():
    radio = FakeRadio("civ", 19200, addr=0x94, civ_mode=0x01, civ_data=1)   # was USB-D
    msg = _rig(radio, "civ", civ_addr=0x94).tune(7_171_000)
    assert radio.sets == [("freq", 7_171_000), ("mode", 0x00)]
    assert msg == "LSB-D (was 14.230 MHz USB)"


def test_tune_off_mode_switch():
    radio = FakeRadio("text", 38400, mode="1")
    _rig(radio, "text").tune(14_230_000, data_mode=False)
    assert radio.sets == [("freq", 14_230_000)]


def _rigctld_tuning_server(state):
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
                cmd = c.recv(64).decode().strip()
                if cmd == "f":
                    c.sendall(b"%d\n" % state["hz"])
                elif cmd.startswith("F "):
                    state["hz"] = int(cmd[2:])
                    c.sendall(b"RPRT 0\n")
                elif cmd == "m":
                    c.sendall(state["mode"].encode() + b"\n2400\n")
                elif cmd.startswith("M "):
                    state["mode"] = cmd.split()[1]
                    state["mode_sets"] += 1
                    c.sendall(b"RPRT 0\n")
    threading.Thread(target=serve, daemon=True).start()
    return srv


def test_rigctld_tune():
    state = {"hz": 7_200_000, "mode": "LSB", "mode_sets": 0}
    srv = _rigctld_tuning_server(state)
    try:
        rig = Rig(CatConfig("rigctld", host="127.0.0.1", tcp_port=srv.getsockname()[1]))
        assert rig.tune(14_230_000) == "PKTUSB (was 7.200 MHz LSB)"
        assert state == {"hz": 14_230_000, "mode": "PKTUSB", "mode_sets": 1}
        assert rig.read_hz() == 14_230_000
        assert rig.tune(14_233_000) == "PKTUSB (was 14.230 MHz)" and state["mode_sets"] == 1
        assert rig.tune(14_233_000) == "PKTUSB"                  # nothing to change
        assert rig.tune(7_171_000) == "PKTLSB (was 14.233 MHz PKTUSB)"
        assert state["mode"] == "PKTLSB"
    finally:
        srv.close()


def test_flrig_tune_uses_the_radios_own_data_mode_name():
    state = {"hz": 7_200_000.0, "mode": "LSB"}
    srv = SimpleXMLRPCServer(("127.0.0.1", 0), logRequests=False, allow_none=True)
    srv.register_function(lambda: str(int(state["hz"])), "rig.get_vfo")
    srv.register_function(lambda hz: state.update(hz=hz) or 0, "rig.set_vfo")
    srv.register_function(lambda: state["mode"], "rig.get_mode")
    srv.register_function(lambda: ["LSB", "USB", "CW", "LSB-D", "USB-D"], "rig.get_modes")
    srv.register_function(lambda m: state.update(mode=m) or 0, "rig.set_mode")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        rig = Rig(CatConfig("flrig", host="127.0.0.1", tcp_port=srv.server_address[1]))
        assert rig.tune(14_230_000) == "USB-D (was 7.200 MHz LSB)"
        assert state == {"hz": 14_230_000.0, "mode": "USB-D"} and rig.read_hz() == 14_230_000
        assert rig.tune(7_171_000) == "LSB-D (was 14.230 MHz USB-D)"
        assert state["mode"] == "LSB-D"
    finally:
        srv.shutdown()


def test_old_config_without_tune_setting_defaults_on():
    old = '{"kind": "serial", "protocol": "text", "port": "COM7", "baud": 38400}'
    assert CatConfig.from_json(old).tune is True
