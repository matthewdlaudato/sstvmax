"""PTT safety and radio guessing, with a fake serial port."""

import pytest

import serial
from sstvmax.radio import (AudioDevice, Ptt, SerialPort, guess_ptt_port,
                           guess_radio_audio)


class FakeSerial:
    instances = []

    def __init__(self):
        self.port = None
        self.baudrate = None
        self.is_open = False
        self.log = []                 # (line, value, port_open)
        self._rts = self._dtr = None
        FakeSerial.instances.append(self)

    @property
    def rts(self):
        return self._rts

    @rts.setter
    def rts(self, v):
        self._rts = v
        self.log.append(("rts", v, self.is_open))

    @property
    def dtr(self):
        return self._dtr

    @dtr.setter
    def dtr(self, v):
        self._dtr = v
        self.log.append(("dtr", v, self.is_open))

    def open(self):
        # a real port applies the pre-set RTS/DTR levels as it opens
        assert self._rts is False and self._dtr is False, "lines must be low before open"
        self.is_open = True

    def close(self):
        self.is_open = False


@pytest.fixture
def fake_serial(monkeypatch):
    FakeSerial.instances.clear()
    monkeypatch.setattr(serial, "Serial", FakeSerial)
    return FakeSerial


def test_rts_ptt_cycle(fake_serial):
    p = Ptt("RTS", "COM6")
    p.key()
    s = fake_serial.instances[0]
    assert s.is_open and s.rts is True and s.dtr is False and p.keyed
    p.unkey()
    assert not s.is_open and s.rts is False and not p.keyed
    assert s.log[0] == ("rts", False, False)        # low before the port opened


def test_dtr_ptt(fake_serial):
    p = Ptt("DTR", "COM6")
    p.key()
    s = fake_serial.instances[0]
    assert s.dtr is True and s.rts is False
    p.unkey()
    assert s.dtr is False


def test_vox_and_none_never_touch_a_port(fake_serial):
    for m in ("VOX", "None"):
        p = Ptt(m, "COM6")
        p.key()
        p.unkey()
    assert fake_serial.instances == []


def test_unkey_is_safe_when_not_keyed(fake_serial):
    Ptt("RTS", "COM6").unkey()


def test_key_without_port_refuses(fake_serial):
    with pytest.raises(RuntimeError):
        Ptt("RTS", None).key()


def test_double_key_opens_once(fake_serial):
    p = Ptt("RTS", "COM6")
    p.key()
    p.key()
    assert len(fake_serial.instances) == 1
    p.unkey()


def test_guess_yaesu_standard_port():
    ports = [SerialPort("COM3", "Intel(R) Active Management Technology - SOL"),
             SerialPort("COM5", "Silicon Labs Dual CP2105 USB to UART Bridge: Enhanced COM Port"),
             SerialPort("COM6", "Silicon Labs Dual CP2105 USB to UART Bridge: Standard COM Port")]
    assert guess_ptt_port(ports).device == "COM6"


def test_guess_nothing_without_a_radio():
    assert guess_ptt_port([SerialPort("/dev/cu.Bluetooth-Incoming-Port", "n/a")]) is None
    assert guess_radio_audio([AudioDevice(0, "MacBook Pro Microphone", True)]) is None


def test_guess_usb_codec():
    devs = [AudioDevice(1, "Microphone Array (Realtek(R) Audio)", True),
            AudioDevice(2, "Microphone (USB Audio CODEC )", True)]
    assert guess_radio_audio(devs).index == 2
