"""The Settings window: device choice, change detection, QRZ save/clear."""

import os
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from sstvmax.cat import CatConfig
from sstvmax.radio import AudioDevice, SerialPort


@pytest.fixture(scope="module")
def app():
    a = QApplication.instance() or QApplication([])
    a.setOrganizationName("SSTVMax")
    a.setApplicationName("SSTVMax-test-settings")
    yield a


@pytest.fixture
def settings(app, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")          # secrets as plain:, no real keychain
    s = QSettings()
    s.clear()
    yield s
    s.clear()


@pytest.fixture
def no_devices(monkeypatch):
    ins = [AudioDevice(0, "Built-in Microphone", True), AudioDevice(1, "USB Audio CODEC", True)]
    outs = [AudioDevice(2, "Speakers", False), AudioDevice(3, "USB Audio CODEC", False)]
    ports = [SerialPort("COM3", "Communications Port"),
             SerialPort("COM6", "Silicon Labs Dual CP2105 USB to UART Bridge: Standard COM Port")]
    for mod in ("sstvmax.app.settings",):
        monkeypatch.setattr(f"{mod}.list_audio_devices", lambda: (ins, outs))
        monkeypatch.setattr(f"{mod}.list_serial_ports", lambda: ports)
    return ins, outs, ports


def test_pick_device_prefers_saved_then_radio_then_first():
    from sstvmax.app.settings import pick_device
    devs = [AudioDevice(0, "Speakers", False), AudioDevice(3, "USB Audio CODEC", False)]
    assert pick_device(devs, "Speakers").index == 0
    assert pick_device(devs, "").index == 3                 # looks like a radio
    assert pick_device(devs, "Unplugged thing").index == 3
    assert pick_device([AudioDevice(0, "Speakers", False)], "").index == 0
    assert pick_device([], "x") is None


def test_pick_port():
    from sstvmax.app.settings import pick_port
    ports = [SerialPort("COM3", "Communications Port"),
             SerialPort("COM6", "Silicon Labs CP2105: Standard COM Port")]
    assert pick_port(ports, "COM3") == "COM3"
    assert pick_port(ports, "") == ""                       # "(none)" was chosen
    assert pick_port(ports, None) == "COM6"                 # never set: guess
    assert pick_port(ports, "COM9") == "COM6"               # unplugged: guess


def test_ok_saves_only_what_changed(settings, no_devices):
    from sstvmax.app.settings import SettingsDialog
    settings.setValue("op/call", "KC1VXV")
    settings.setValue("op/license", "General")
    d = SettingsDialog(None, CatConfig())
    assert d.audio.cb_in.currentText() == "USB Audio CODEC"        # first run: radio guessed
    assert d.audio.cb_port.currentData() == "COM6"
    d.station.ed_grid.setText("FN42")
    d.pictures.cb_audio.setChecked(True)
    d._ok()
    assert "op/grid" in d.changed and "rx/save_audio" in d.changed
    assert "op/call" not in d.changed and "op/license" not in d.changed
    assert "qrz" not in d.changed and "rx/folder" not in d.changed
    assert settings.value("rx/save_audio", type=bool) is True
    assert settings.value("radio/port") == "COM6"

    d2 = SettingsDialog(None, CatConfig())                          # nothing touched
    d2._ok()
    assert d2.changed == set()


def test_wav_saving_is_off_by_default(settings, no_devices):
    from sstvmax.app.settings import SettingsDialog
    assert SettingsDialog(None, CatConfig()).pictures.cb_audio.isChecked() is False


def test_qrz_save_and_clear(settings, no_devices):
    from sstvmax.app.settings import QrzTab
    from sstvmax.credentials import unprotect
    t = QrzTab(settings)
    t.ed_user.setText("KC1VXV")
    t.ed_pass.setText("pw")
    assert t.save(settings) is True
    assert unprotect(settings.value("qrz/pass")) == "pw"
    assert QrzTab(settings).save(settings) is False                 # unchanged
    t = QrzTab(settings)
    for ed in (t.ed_user, t.ed_pass, t.ed_key):
        ed.clear()
    assert t.save(settings) is True
    assert not settings.contains("qrz/user") and not settings.contains("qrz/pass")


def test_cat_tab_round_trips_the_config(settings, no_devices):
    from sstvmax.app.settings import SettingsDialog
    cfg = CatConfig("serial", "text", "COM6", 38400, name="Yaesu FT-710", tune=False)
    assert SettingsDialog(None, cfg).cat_config() == cfg
