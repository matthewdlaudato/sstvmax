"""The Settings window: everything set up once, kept off the main window.

Tabs: Station (call, grid, license), Audio & PTT, CAT, QRZ.com, Pictures.
Nothing is saved until OK; MainWindow then applies what changed.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from PySide6.QtCore import QSettings, QStandardPaths, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QTabWidget, QVBoxLayout, QWidget)

from ..cat import FLRIG_PORT, RIGCTLD_PORT, CatConfig, CatError, Rig
from ..credentials import forget, protect, unprotect
from ..license import CLASSES
from ..qrz import QrzClient, QrzError, QrzLogbook
from ..radio import (PTT_METHODS, guess_ptt_port, guess_radio_audio, list_audio_devices,
                     list_serial_ports)
from .widgets import ElidedLabel
from .workers import CatFinder

CALL_RE = re.compile(r"^([A-Z0-9]{1,4}/)?[A-Z0-9]{1,3}[0-9][A-Z0-9]{0,3}[A-Z](/[A-Z0-9]{1,4})?$")


def looks_like_call(call: str) -> bool:
    return bool(CALL_RE.match(call.strip().upper()))


def select_data(cb: QComboBox, value) -> bool:
    i = cb.findData(value)
    if i >= 0:
        cb.setCurrentIndex(i)
    return i >= 0


def select_text(cb: QComboBox, text: str) -> bool:
    i = cb.findText(text)
    if i >= 0:
        cb.setCurrentIndex(i)
    return i >= 0


# ------------------------------------------------------------ where things go

def default_pictures_dir() -> Path:
    """Pictures/SSTVMax: easy to find, and kept apart from the program so
    uninstalling or upgrading never touches received pictures."""
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation)
    return Path(base) / "SSTVMax"


def history_dir() -> Path:
    d = Path(QSettings().value("rx/folder", "") or default_pictures_dir())
    d.mkdir(parents=True, exist_ok=True)
    return d


# ------------------------------------------------------------ which devices

def pick_device(devs: list, saved: str):
    """The saved sound device if it's there; else one that looks like a radio; else the first."""
    return (next((d for d in devs if d.name == saved), None) if saved else None) \
        or guess_radio_audio(devs) or (devs[0] if devs else None)


def pick_port(ports: list, saved: str | None) -> str:
    """The saved PTT port if it's there ('' = none chosen); else one that looks like a radio's."""
    if saved is not None and (saved == "" or any(p.device == saved for p in ports)):
        return saved
    p = guess_ptt_port(ports)
    return p.device if p else ""


def secrets_note() -> str:
    where = {"win32": "readable only by your Windows account on this PC",
             "darwin": "in your Mac's login keychain"}.get(sys.platform, "on this computer")
    return (f"Your password and API key are stored encrypted, {where}. They are sent only to "
            "QRZ.com, over a secure (HTTPS) connection, and never anywhere else.")


# ------------------------------------------------------------ tabs

class StationTab(QWidget):
    def __init__(self, s: QSettings):
        super().__init__()
        v = QVBoxLayout(self)
        intro = QLabel("Your call is put on the pictures you send (that's your station ID), and "
                       "your license class lets SSTVMax warn you before transmitting outside "
                       "your privileges.")
        intro.setWordWrap(True)
        v.addWidget(intro)
        f = QFormLayout()
        self.ed_call = QLineEdit(s.value("op/call", ""))
        self.ed_grid = QLineEdit(s.value("op/grid", ""))
        self.ed_call.setPlaceholderText("e.g. KC1VXV")
        self.ed_grid.setPlaceholderText("optional, e.g. FN42")
        self.ed_call.textEdited.connect(self._upper)
        self.cb_cls = QComboBox()
        self.cb_cls.addItems(CLASSES)
        self.cb_cls.setCurrentText(s.value("op/license", "General"))
        self.cb_cls.setToolTip("US license class: Transmit warns if the frequency is outside "
                               "your privileges. Choose “Not US” to turn the check off.")
        f.addRow("My call", self.ed_call)
        f.addRow("My grid", self.ed_grid)
        f.addRow("License class", self.cb_cls)
        v.addLayout(f)
        v.addStretch(1)

    def _upper(self, t):
        pos = self.ed_call.cursorPosition()
        self.ed_call.setText(t.upper())
        self.ed_call.setCursorPosition(pos)

    def check(self) -> bool:
        call = self.ed_call.text().strip().upper()
        if call and not looks_like_call(call):
            r = QMessageBox.question(self, "My call",
                                     f"“{call}” doesn't look like a call sign. Use it anyway?")
            return r == QMessageBox.StandardButton.Yes
        return True

    def values(self) -> dict:
        return {"op/call": self.ed_call.text().strip().upper(),
                "op/grid": self.ed_grid.text().strip(),
                "op/license": self.cb_cls.currentText()}


class AudioTab(QWidget):
    find_cat = Signal()                 # Find my radio: look for CAT too

    def __init__(self, s: QSettings):
        super().__init__()
        self.s = s
        v = QVBoxLayout(self)
        intro = QLabel("The sound devices and serial port of your radio's USB connection (or "
                       "your interface, such as a Digirig or SignaLink). Find my radio picks "
                       "the ones that look like a radio, and looks for CAT too.")
        intro.setWordWrap(True)
        v.addWidget(intro)
        f = QFormLayout()
        self.cb_in, self.cb_out = QComboBox(), QComboBox()
        self.cb_ptt, self.cb_port = QComboBox(), QComboBox()
        self.cb_ptt.addItems(PTT_METHODS)
        self.cb_ptt.setToolTip("RTS or DTR: SSTVMax keys the radio through the serial port. "
                               "VOX: the radio keys itself on the audio. None: you key it.")
        f.addRow("Audio in (from the radio)", self.cb_in)
        f.addRow("Audio out (to the radio)", self.cb_out)
        ptt = QHBoxLayout()
        ptt.addWidget(self.cb_ptt)
        ptt.addWidget(QLabel("port"))
        ptt.addWidget(self.cb_port, 1)
        f.addRow("PTT", ptt)
        v.addLayout(f)
        row = QHBoxLayout()
        b_find = QPushButton("Find my radio")
        b_find.setToolTip("Pick the devices that look like a radio's USB connection, "
                          "and look for CAT")
        b_find.clicked.connect(self._find)
        b_refresh = QPushButton("Refresh")
        b_refresh.setToolTip("Look again for sound devices and serial ports")
        b_refresh.clicked.connect(lambda: self.fill(keep=True))
        row.addWidget(b_find)
        row.addWidget(b_refresh)
        row.addStretch(1)
        v.addLayout(row)
        self.lb_found = QLabel()
        self.lb_found.setWordWrap(True)
        v.addWidget(self.lb_found)
        tip = QLabel("After a change, press Tune (beside Transmit) to check PTT and the audio level.")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#555;")
        v.addWidget(tip)
        v.addStretch(1)
        self.cb_ptt.currentIndexChanged.connect(self._ptt_changed)
        self.fill(keep=False)
        select_text(self.cb_ptt, s.value("radio/ptt", "RTS"))
        self._ptt_changed()

    def fill(self, keep: bool):
        """List the devices; select what was chosen (keep) or saved."""
        ins, outs = list_audio_devices()
        ports = list_serial_ports()
        if keep:
            want_in, want_out = self.cb_in.currentText(), self.cb_out.currentText()
            want_port = self.cb_port.currentData()
        else:
            want_in = self.s.value("radio/audio_in", "")
            want_out = self.s.value("radio/audio_out", "")
            want_port = self.s.value("radio/port") if self.s.contains("radio/port") else None
        for cb, devs, want in ((self.cb_in, ins, want_in), (self.cb_out, outs, want_out)):
            cb.clear()
            for d in devs:
                cb.addItem(d.name, d.index)
            d = pick_device(devs, want)
            if d is not None:
                select_data(cb, d.index)
        self.cb_port.clear()
        self.cb_port.addItem("(none)", "")
        for p in ports:
            self.cb_port.addItem(str(p), p.device)
        select_data(self.cb_port, pick_port(ports, want_port))

    def _ptt_changed(self, *_):
        self.cb_port.setEnabled(self.cb_ptt.currentText() in ("RTS", "DTR"))

    def _find(self):
        ins, outs = list_audio_devices()
        ports = list_serial_ports()
        self.fill(keep=True)
        a_in, a_out, port = guess_radio_audio(ins), guess_radio_audio(outs), guess_ptt_port(ports)
        if a_in:
            select_data(self.cb_in, a_in.index)
        if a_out:
            select_data(self.cb_out, a_out.index)
        if port:
            select_data(self.cb_port, port.device)
        found = [x for x in (a_in and f"Audio in: {a_in.name}", a_out and f"Audio out: {a_out.name}",
                             port and f"PTT port: {port}") if x]
        if found:
            self.lb_found.setStyleSheet("color:#070;")
            self.lb_found.setText("Picked:\n" + "\n".join(found) + "\nLooking for CAT…")
        else:
            self.lb_found.setStyleSheet("color:#b00;")
            self.lb_found.setText("Didn't recognise a radio. Is it switched on and plugged in by "
                                  "USB? Choose the devices by hand, or press Refresh and try "
                                  "again.\nLooking for CAT…")
        self.find_cat.emit()

    def cat_result(self, text: str):
        self.lb_found.setText(self.lb_found.text().replace("Looking for CAT…", text))

    def values(self) -> dict:
        return {"radio/audio_in": self.cb_in.currentText(),
                "radio/audio_out": self.cb_out.currentText(),
                "radio/ptt": self.cb_ptt.currentText(),
                "radio/port": self.cb_port.currentData() or ""}


class CatTab(QWidget):
    """How SSTVMax reads (and tunes) the radio: a serial port, rigctld or flrig."""

    searched = Signal(str)              # one-line result of a search

    KINDS = [("off", "Off (type the frequency)"), ("serial", "Radio's USB / serial port"),
             ("rigctld", "rigctld (Hamlib), shared with other programs"),
             ("flrig", "flrig, shared with other programs")]
    PROTOCOLS = [("text", "Yaesu (FT-710, 991, DX10/101) · Kenwood · Elecraft · Flex"),
                 ("civ", "Icom CI-V"),
                 ("yaesu5", "Older Yaesu (FT-817, 857, 897)")]
    BAUDS = [4800, 9600, 19200, 38400, 57600, 115200]

    def __init__(self, cfg: CatConfig, ports):
        super().__init__()
        self.cfg = cfg
        self.ports = ports
        self.finder = None
        outer = QVBoxLayout(self)
        intro = QLabel("With CAT, the Freq box follows your radio's VFO, and SSTVMax can tune the "
                       "radio. It only sets the frequency and mode, like turning the dial: it never "
                       "changes a menu setting, so other programs (WSJT-X, fldigi) keep working as "
                       "before. Only one program can use the radio's port at a time; to run beside "
                       "WSJT-X, use rigctld or flrig.")
        intro.setWordWrap(True)
        outer.addWidget(intro)

        f = QFormLayout()
        self.cb_kind = QComboBox()
        for key, label in self.KINDS:
            self.cb_kind.addItem(label, key)
        f.addRow("Connect by", self.cb_kind)
        outer.addLayout(f)

        self.serial_box = QWidget()
        sf = QFormLayout(self.serial_box)
        sf.setContentsMargins(0, 0, 0, 0)
        self.cb_port = QComboBox()
        for p in ports:
            self.cb_port.addItem(str(p), p.device)
        self.cb_proto = QComboBox()
        for key, label in self.PROTOCOLS:
            self.cb_proto.addItem(label, key)
        self.cb_baud = QComboBox()
        for b in self.BAUDS:
            self.cb_baud.addItem(str(b), b)
        self.ed_civ = QLineEdit()
        self.ed_civ.setPlaceholderText("hex, e.g. 94 for an IC-7300")
        self.ed_civ.setMaximumWidth(180)
        self.cb_rts = QCheckBox("Hold RTS on (some Yaesu radios need it)")
        self.cb_rts.setToolTip("Only for a port used just for CAT, like Yaesu's Enhanced COM "
                               "Port. Never on a port whose RTS keys PTT: it would transmit.")
        sf.addRow("Port", self.cb_port)
        sf.addRow("Radio type", self.cb_proto)
        sf.addRow("Speed (baud)", self.cb_baud)
        sf.addRow("CI-V address", self.ed_civ)
        sf.addRow("", self.cb_rts)
        outer.addWidget(self.serial_box)

        self.net_box = QWidget()
        nf = QFormLayout(self.net_box)
        nf.setContentsMargins(0, 0, 0, 0)
        self.ed_host = QLineEdit()
        self.ed_tcp = QLineEdit()
        self.ed_tcp.setMaximumWidth(100)
        nf.addRow("Host", self.ed_host)
        nf.addRow("Port", self.ed_tcp)
        outer.addWidget(self.net_box)

        self.cb_tune = QCheckBox("Tune the radio when SSTVMax starts and when I pick a frequency")
        self.cb_tune.setToolTip(
            "Sets the radio to the frequency in SSTVMax and to its data mode for SSTV: "
            "DATA-U on Yaesu, USB-D on Icom, PKTUSB through rigctld (DATA-L, LSB-D and PKTLSB "
            "below 10 MHz, where SSTV is on LSB). Kenwood, Elecraft and "
            "older Yaesu radios get the frequency only. At start it uses the frequency you "
            "last picked, or last received or sent a picture on.")
        self.cb_tune.setChecked(cfg.tune)
        outer.addWidget(self.cb_tune)

        row = QHBoxLayout()
        self.b_find = QPushButton("Search for my radio")
        self.b_find.setToolTip("Try rigctld, flrig and every serial port at the usual speeds. "
                               "Don't use with an FT-817/857/897: choose it by hand.")
        self.b_find.clicked.connect(lambda: self.search(all_ports=True))
        self.b_test = QPushButton("Test")
        self.b_test.clicked.connect(self._test)
        row.addWidget(self.b_find)
        row.addWidget(self.b_test)
        row.addStretch(1)
        outer.addLayout(row)
        self.lb_status = QLabel()
        self.lb_status.setWordWrap(True)
        outer.addWidget(self.lb_status)
        outer.addStretch(1)

        self._show_config(cfg)
        self.cb_kind.currentIndexChanged.connect(self._kind_changed)
        self.cb_proto.currentIndexChanged.connect(self._proto_changed)
        self._kind_changed()

    def _show_config(self, c: CatConfig):
        select_data(self.cb_kind, c.kind)
        if c.port and not select_data(self.cb_port, c.port):
            self.cb_port.addItem(c.port, c.port)
            select_data(self.cb_port, c.port)
        select_data(self.cb_proto, c.protocol or "text")
        select_data(self.cb_baud, c.baud or 38400)
        self.ed_civ.setText(f"{c.civ_addr:02X}" if c.civ_addr else "")
        self.cb_rts.setChecked(c.rts)
        self.ed_host.setText(c.host or "127.0.0.1")
        self.ed_tcp.setText(str(c.tcp_port) if c.tcp_port else "")

    def _kind_changed(self, *_):
        kind = self.cb_kind.currentData()
        self.serial_box.setVisible(kind == "serial")
        self.net_box.setVisible(kind in ("rigctld", "flrig"))
        if kind in ("rigctld", "flrig") and not self.ed_tcp.text().strip():
            self.ed_tcp.setText(str(RIGCTLD_PORT if kind == "rigctld" else FLRIG_PORT))
        self.b_test.setEnabled(kind != "off" and self.finder is None)
        self.cb_tune.setVisible(kind != "off")
        self._proto_changed()

    def _proto_changed(self, *_):
        self.ed_civ.setEnabled(self.cb_proto.currentData() == "civ")

    def config(self) -> CatConfig:
        kind = self.cb_kind.currentData()
        try:
            civ = int(self.ed_civ.text().strip() or "0", 16)
        except ValueError:
            civ = 0
        try:
            tcp = int(self.ed_tcp.text().strip() or "0")
        except ValueError:
            tcp = 0
        name = self.cfg.name if (kind == self.cfg.kind) else ""
        return CatConfig(kind=kind, protocol=self.cb_proto.currentData(),
                         port=self.cb_port.currentData() or "", baud=self.cb_baud.currentData(),
                         civ_addr=civ, rts=self.cb_rts.isChecked(),
                         host=self.ed_host.text().strip() or "127.0.0.1", tcp_port=tcp, name=name,
                         tune=self.cb_tune.isChecked())

    def _say(self, ok: bool | None, text: str):
        self.lb_status.setStyleSheet("" if ok is None else ("color:#070;" if ok else "color:#b00;"))
        self.lb_status.setText(text)
        self.lb_status.repaint()

    def _test(self):
        c = self.config()
        if c.kind == "serial" and c.protocol == "civ" and not c.civ_addr:
            self._say(False, "Enter the radio's CI-V address, or use Search")
            return
        self._say(None, "Asking the radio…")
        rig = Rig(c)
        try:
            hz = rig.read_hz()
        except CatError as e:
            self._say(False, str(e))
            return
        finally:
            rig.close()
        self._say(True, f"The radio says {hz / 1e6:.6f} MHz")

    def search(self, all_ports: bool):
        """all_ports=False: only ports that look like a radio's (Find my radio)."""
        if self.finder is not None:
            return
        self.b_find.setEnabled(False)
        self.b_test.setEnabled(False)
        self.finder = CatFinder(self.ports, all_ports=all_ports)
        self.finder.progress.connect(lambda m: self._say(None, m))
        self.finder.found.connect(self._found)
        self.finder.start()

    def _found(self, cfg, notes):
        self.finder.wait(1000)
        self.finder = None
        self.b_find.setEnabled(True)
        self.b_test.setEnabled(True)
        if cfg is None:
            self._say(False, "No radio answered." + ("\n" + "\n".join(notes) if notes else "")
                      + "\nIs it on and plugged in? Is another program using its port?")
            self.searched.emit("CAT: no radio answered (see the CAT tab)")
            return
        self.cfg = cfg
        self._show_config(cfg)
        self._kind_changed()
        self._say(True, f"Found {cfg.describe()}. Press OK to use it.")
        self.searched.emit(f"CAT: {cfg.describe()}")

    def cancel_search(self):
        if self.finder is not None:
            self.finder.cancel()
            self.finder.wait(5000)
            self.finder = None


class QrzTab(QWidget):
    """QRZ.com login (for lookups) and logbook API key (for uploads), each with a Test button."""

    def __init__(self, s: QSettings):
        super().__init__()
        user = s.value("qrz/user", "")
        password = unprotect(s.value("qrz/pass", ""))
        key = unprotect(s.value("qrz/logbook_key", ""))
        outer = QVBoxLayout(self)

        look = QGroupBox("Look up the other station")
        lv = QVBoxLayout(look)
        intro = QLabel("SSTVMax looks up the call you type in DX call and shows their name and "
                       "location. Use them on pictures with {DX_NAME}, {DX_QTH} and {DX_GRID}; "
                       "Log QSO saves them too. Full details need a QRZ XML subscription.")
        intro.setWordWrap(True)
        lv.addWidget(intro)
        f = QFormLayout()
        self.ed_user, self.ed_pass = QLineEdit(user), QLineEdit(password)
        self.ed_user.setPlaceholderText("usually your call sign")
        self.ed_pass.setEchoMode(QLineEdit.EchoMode.Password)
        f.addRow("Username", self.ed_user)
        f.addRow("Password", self.ed_pass)
        lv.addLayout(f)
        self.lb_result = QLabel()
        lv.addLayout(self._test_row(self._test, self.lb_result))
        outer.addWidget(look)

        book = QGroupBox("Send contacts to my QRZ logbook")
        bv = QVBoxLayout(book)
        about = QLabel("Log QSO also adds the contact to your QRZ.com logbook. This uses the "
                       "logbook's API key, not your password: on QRZ.com open your Logbook, "
                       "then Settings, and copy the API key. Needs a QRZ subscription.")
        about.setWordWrap(True)
        bv.addWidget(about)
        self.cb_upload = QCheckBox("Send each logged QSO to my QRZ logbook")
        self.cb_upload.setChecked(s.value("qrz/upload", False, type=bool))
        bv.addWidget(self.cb_upload)
        f2 = QFormLayout()
        self.ed_key = QLineEdit(key)
        self.ed_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.ed_key.setPlaceholderText("e.g. ABCD-1234-EF56-7890")
        self.ed_key.textEdited.connect(lambda t: t.strip() and self.cb_upload.setChecked(True))
        f2.addRow("API key", self.ed_key)
        bv.addLayout(f2)
        self.lb_key_result = QLabel()
        bv.addLayout(self._test_row(self._test_key, self.lb_key_result))
        outer.addWidget(book)

        privacy = QLabel(secrets_note())
        privacy.setWordWrap(True)
        privacy.setStyleSheet("color:#555;")
        outer.addWidget(privacy)

        row = QHBoxLayout()
        self.b_remove = QPushButton("Remove saved login")
        self.b_remove.setToolTip("Clear your QRZ username, password and API key (removed from "
                                 "this computer when you press OK)")
        self.b_remove.setEnabled(bool(user or password or key))
        self.b_remove.clicked.connect(self._remove)
        row.addWidget(self.b_remove)
        row.addStretch(1)
        outer.addLayout(row)
        outer.addStretch(1)

    @staticmethod
    def _test_row(slot, label: QLabel) -> QHBoxLayout:
        row = QHBoxLayout()
        b = QPushButton("Test")
        b.clicked.connect(slot)
        label.setWordWrap(True)
        row.addWidget(b)
        row.addWidget(label, 1)
        return row

    @staticmethod
    def _show(label: QLabel, ok: bool, text: str):
        label.setStyleSheet("color:#070;" if ok else "color:#b00;")
        label.setText(text)

    def _test(self):
        self.lb_result.setText("Checking…")
        self.lb_result.repaint()
        try:
            sub = QrzClient(self.ed_user.text(), self.ed_pass.text()).login()
        except QrzError as e:
            self._show(self.lb_result, False, str(e))
            return
        if not sub or "non-subscriber" in sub.lower():
            self._show(self.lb_result, True, "Logged in (no XML subscription: name and country only)")
        else:
            self._show(self.lb_result, True, f"Logged in. XML subscription until {sub}")

    def _test_key(self):
        self.lb_key_result.setText("Checking…")
        self.lb_key_result.repaint()
        try:
            self._show(self.lb_key_result, True, QrzLogbook(self.ed_key.text()).status())
        except QrzError as e:
            self._show(self.lb_key_result, False, str(e))

    def _remove(self):
        r = QMessageBox.question(self, "Remove saved login",
                                 "Clear your QRZ username, password and logbook API key? They are "
                                 "removed from this computer when you press OK. Lookups and "
                                 "logbook uploads stop until you enter them again. Nothing "
                                 "changes on QRZ.com.")
        if r == QMessageBox.StandardButton.Yes:
            for ed in (self.ed_user, self.ed_pass, self.ed_key):
                ed.clear()
            self.cb_upload.setChecked(False)
            self.lb_result.clear()
            self.lb_key_result.clear()

    def save(self, s: QSettings) -> bool:
        """Store what's in the tab; True if anything changed."""
        user, pw, key = self.ed_user.text().strip(), self.ed_pass.text(), self.ed_key.text().strip()
        upload = bool(key) and self.cb_upload.isChecked()
        before = (s.value("qrz/user", ""), unprotect(s.value("qrz/pass", "")),
                  unprotect(s.value("qrz/logbook_key", "")), s.value("qrz/upload", False, type=bool))
        if (user, pw, key, upload) == before:
            return False
        if not (user or pw or key):                    # cleared: forget it all
            for k in ("qrz/pass", "qrz/logbook_key"):
                forget(s.value(k, ""))
            for k in ("qrz/user", "qrz/pass", "qrz/logbook_key", "qrz/upload"):
                s.remove(k)
            return True
        s.setValue("qrz/user", user)
        s.setValue("qrz/pass", protect(pw, "qrz/pass"))
        s.setValue("qrz/logbook_key", protect(key, "qrz/logbook_key"))
        s.setValue("qrz/upload", upload)
        return True


class PicturesTab(QWidget):
    def __init__(self, s: QSettings):
        super().__init__()
        v = QVBoxLayout(self)
        box = QGroupBox("Received pictures are saved in")
        bv = QVBoxLayout(box)
        self.folder = s.value("rx/folder", "") or str(default_pictures_dir())
        self.lb_folder = ElidedLabel()
        self.lb_folder.setText(self.folder)
        row = QHBoxLayout()
        b_change = QPushButton("Change…")
        b_change.setToolTip("Choose where received pictures are saved")
        b_change.clicked.connect(self._change)
        b_open = QPushButton("Open folder")
        b_open.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self.folder)))
        row.addWidget(b_change)
        row.addWidget(b_open)
        row.addStretch(1)
        bv.addWidget(self.lb_folder)
        bv.addLayout(row)
        v.addWidget(box)
        self.cb_audio = QCheckBox("Also save the audio of each received picture (WAV)")
        self.cb_audio.setToolTip("For troubleshooting: about 3 MB for a two-minute picture. "
                                 "The Save audio button keeps the last 5 minutes whenever you "
                                 "need it, whatever this is set to.")
        self.cb_audio.setChecked(s.value("rx/save_audio", False, type=bool))
        v.addWidget(self.cb_audio)
        v.addStretch(1)

    def _change(self):
        d = QFileDialog.getExistingDirectory(self, "Save received pictures in", self.folder)
        if d:
            self.folder = d
            self.lb_folder.setText(d)

    def values(self) -> dict:
        folder = "" if self.folder == str(default_pictures_dir()) else self.folder
        return {"rx/folder": folder, "rx/save_audio": self.cb_audio.isChecked()}


# ------------------------------------------------------------ the window

class SettingsDialog(QDialog):
    TABS = ["Station", "Audio & PTT", "CAT", "QRZ.com", "Pictures"]

    def __init__(self, parent, cat_cfg: CatConfig, tab: str | None = None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(560)
        self.s = QSettings()
        self.changed: set[str] = set()
        outer = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.station = StationTab(self.s)
        self.audio = AudioTab(self.s)
        self.cat = CatTab(cat_cfg, list_serial_ports())
        self.qrz = QrzTab(self.s)
        self.pictures = PicturesTab(self.s)
        for w, name in zip((self.station, self.audio, self.cat, self.qrz, self.pictures),
                           self.TABS):
            self.tabs.addTab(w, name.replace("&", "&&"))        # "&" alone = shortcut key
        if tab in self.TABS:
            self.tabs.setCurrentIndex(self.TABS.index(tab))
        outer.addWidget(self.tabs)
        self.audio.find_cat.connect(lambda: self.cat.search(all_ports=False))
        self.cat.searched.connect(self.audio.cat_result)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                              QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        outer.addWidget(bb)

    def cat_config(self) -> CatConfig:
        return self.cat.config()

    def _ok(self):
        if not self.station.check():
            self.tabs.setCurrentWidget(self.station)
            return
        self.cat.cancel_search()
        values = {**self.station.values(), **self.audio.values(), **self.pictures.values()}
        for k, v in values.items():
            if isinstance(v, bool):
                old = self.s.value(k, False, type=bool)
            elif self.s.contains(k):
                old = self.s.value(k)
            else:          # never set: "" is no change, except a port: "(none)" is a choice
                old = None if k == "radio/port" else ""
            if old != v:
                self.changed.add(k)
                self.s.setValue(k, v)
        if self.qrz.save(self.s):
            self.changed.add("qrz")
        self.accept()

    def done(self, r):
        self.cat.cancel_search()
        super().done(r)
