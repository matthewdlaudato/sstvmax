"""The SSTVMax main window."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from PIL import Image
import time

from PySide6.QtCore import QFile, QSettings, QSize, QStandardPaths, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QIcon, QKeySequence
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QCheckBox,
                               QFormLayout, QGridLayout, QGroupBox,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMainWindow, QMenu, QMessageBox, QProgressBar,
                               QPushButton, QSlider, QSplitter, QVBoxLayout, QWidget)
from scipy.io import wavfile

from .. import COPYRIGHT, SOURCE_URL, __version__
from ..dsp import MODES, encode
from ..dsp.encoder import vis_tones
from ..imaging import fit_to_frame
from ..license import CLASSES, can_transmit, listen_only
from ..logbook import Qso, adif_record, append_qso, band_for, parse_mhz
from ..overlay import INSET_CORNERS, MACROS, PRESETS, expand, render
from ..radio import (AUDIO_RATE, PTT_METHODS, Ptt, guess_ptt_port, guess_radio_audio,
                     list_audio_devices, list_serial_ports)
from .widgets import (DropImageView, ElidedLabel, ImageView, LevelMeter, Waterfall,
                      pil_to_qpixmap)
from .workers import CatFinder, CatPoller, QrzUploadWorker, QrzWorker, RxWorker, TxWorker
from ..credentials import forget, protect, unprotect
from ..qrz import QrzClient, QrzError, QrzLogbook
from ..cat import FLRIG_PORT, RIGCTLD_PORT, CatConfig, CatError, Rig
from ..dsp.live import RX_RATE

IMAGE_FILTER = "Images (*.png *.jpg *.jpeg *.webp *.bmp *.gif *.tif *.tiff)"
TUNE_SECONDS = 10
TUNE_TONES_HZ = [1200, 1500, 1900, 2300]       # sync, black, mid, white: what a picture uses
TUNE_STEP_S = 0.25
LEVEL_MIN_DB = -60.0


def tune_signal(gain: float, rate: int = AUDIO_RATE, seconds: float = TUNE_SECONDS) -> np.ndarray:
    """Step through the tones a picture uses (phase-continuous), so the ALC reads
    the same during Tune as during a real transmission."""
    per = int(TUNE_STEP_S * rate)
    n = int(seconds * rate)
    idx = (np.arange(n) // per) % len(TUNE_TONES_HZ)
    f = np.array(TUNE_TONES_HZ, float)[idx]
    phase = 2 * np.pi * np.cumsum(f) / rate
    return (gain * np.sin(phase)).astype(np.float32)
SSTV_FREQS = ["14.230", "14.233", "14.227", "7.171", "7.173", "3.845", "3.730",
              "21.340", "28.680", "145.500"]


CALL_RE = re.compile(r"^([A-Z0-9]{1,4}/)?[A-Z0-9]{1,3}[0-9][A-Z0-9]{0,3}[A-Z](/[A-Z0-9]{1,4})?$")


def looks_like_call(call: str) -> bool:
    return bool(CALL_RE.match(call.strip().upper()))


class StationDialog(QDialog):
    """Asked once, on first run: call, grid and license class."""

    def __init__(self, parent, call="", grid="", cls="General"):
        super().__init__(parent)
        self.setWindowTitle("Welcome to SSTVMax")
        self.setMinimumWidth(460)
        outer = QVBoxLayout(self)
        f = QFormLayout()
        intro = QLabel("Your call is put on the pictures you send (that's your station ID), and "
                       "your license class lets SSTVMax warn you before transmitting outside "
                       "your privileges. You can change these later in the Radio section.")
        intro.setWordWrap(True)
        outer.addWidget(intro)
        outer.addSpacing(6)
        outer.addLayout(f)
        self.ed_call, self.ed_grid = QLineEdit(call), QLineEdit(grid)
        self.ed_call.setPlaceholderText("e.g. KC1VXV")
        self.ed_grid.setPlaceholderText("optional, e.g. FN42")
        self.ed_call.textEdited.connect(lambda t: self.ed_call.setText(t.upper()))
        self.cb_cls = QComboBox()
        self.cb_cls.addItems(CLASSES)
        self.cb_cls.setCurrentText(cls)
        f.addRow("My call", self.ed_call)
        f.addRow("My grid", self.ed_grid)
        f.addRow("License class", self.cb_cls)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        outer.addWidget(bb)

    def _ok(self):
        call = self.ed_call.text().strip().upper()
        if not call:
            QMessageBox.information(self, "My call", "Please enter your call sign.")
            return
        if not looks_like_call(call):
            r = QMessageBox.question(self, "My call", f"“{call}” doesn't look like a call sign. Use it anyway?")
            if r != QMessageBox.StandardButton.Yes:
                return
        self.accept()


class QrzDialog(QDialog):
    """QRZ.com login (for lookups) and logbook API key (for uploads), each with a Test button."""

    def __init__(self, parent, user="", password="", key="", upload=False):
        super().__init__(parent)
        self.setWindowTitle("QRZ.com")
        self.setMinimumWidth(480)
        self.removed = False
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
        self.cb_upload.setChecked(upload)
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

        privacy = QLabel("Your password and API key are stored encrypted, readable only by your "
                         "Windows account on this PC. They are sent only to QRZ.com, over a "
                         "secure (HTTPS) connection, and never anywhere else.")
        privacy.setWordWrap(True)
        privacy.setStyleSheet("color:#555;")
        outer.addWidget(privacy)

        row = QHBoxLayout()
        self.b_remove = QPushButton("Remove saved login")
        self.b_remove.setToolTip("Delete your QRZ username, password and API key from this PC")
        self.b_remove.setEnabled(bool(user or password or key))
        self.b_remove.clicked.connect(self._remove)
        row.addWidget(self.b_remove)
        row.addStretch(1)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        row.addWidget(bb)
        outer.addLayout(row)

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
                                 "Delete your QRZ username, password and logbook API key from "
                                 "this PC? Lookups and logbook uploads stop until you enter them "
                                 "again. Nothing changes on QRZ.com.")
        if r == QMessageBox.StandardButton.Yes:
            self.removed = True
            self.accept()


class CatDialog(QDialog):
    """How SSTVMax reads the radio's frequency: a serial port, rigctld or flrig."""

    KINDS = [("off", "Off (type the frequency)"), ("serial", "Radio's USB / serial port"),
             ("rigctld", "rigctld (Hamlib), shared with other programs"),
             ("flrig", "flrig, shared with other programs")]
    PROTOCOLS = [("text", "Yaesu (FT-710, 991, DX10/101) · Kenwood · Elecraft · Flex"),
                 ("civ", "Icom CI-V"),
                 ("yaesu5", "Older Yaesu (FT-817, 857, 897)")]
    BAUDS = [4800, 9600, 19200, 38400, 57600, 115200]

    def __init__(self, parent, cfg: CatConfig, ports):
        super().__init__(parent)
        self.setWindowTitle("Radio control (CAT)")
        self.setMinimumWidth(500)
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
            "DATA-U on Yaesu, USB-D on Icom, PKTUSB through rigctld. Kenwood, Elecraft and "
            "older Yaesu radios get the frequency only. At start it uses the frequency you "
            "last picked, or last received or sent a picture on.")
        self.cb_tune.setChecked(cfg.tune)
        outer.addWidget(self.cb_tune)

        row = QHBoxLayout()
        self.b_find = QPushButton("Search for my radio")
        self.b_find.setToolTip("Try rigctld, flrig and every serial port at the usual speeds. "
                               "Don't use with an FT-817/857/897: choose it by hand.")
        self.b_find.clicked.connect(self._find)
        self.b_test = QPushButton("Test")
        self.b_test.clicked.connect(self._test)
        row.addWidget(self.b_find)
        row.addWidget(self.b_test)
        row.addStretch(1)
        outer.addLayout(row)
        self.lb_status = QLabel()
        self.lb_status.setWordWrap(True)
        outer.addWidget(self.lb_status)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        outer.addWidget(bb)

        self._show_config(cfg)
        self.cb_kind.currentIndexChanged.connect(self._kind_changed)
        self.cb_proto.currentIndexChanged.connect(self._proto_changed)
        self._kind_changed()

    def _show_config(self, c: CatConfig):
        MainWindow._select_data(self.cb_kind, c.kind)
        if c.port and not MainWindow._select_data(self.cb_port, c.port):
            self.cb_port.addItem(c.port, c.port)
            MainWindow._select_data(self.cb_port, c.port)
        MainWindow._select_data(self.cb_proto, c.protocol or "text")
        MainWindow._select_data(self.cb_baud, c.baud or 38400)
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
        self.b_test.setEnabled(kind != "off")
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

    def _find(self):
        self.b_find.setEnabled(False)
        self.b_test.setEnabled(False)
        self.finder = CatFinder(self.ports, all_ports=True)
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
            return
        self.cfg = cfg
        self._show_config(cfg)
        self._kind_changed()
        self._say(True, f"Found {cfg.describe()}. Press Save to use it.")

    def done(self, r):
        if self.finder is not None:
            self.finder.cancel()
            self.finder.wait(5000)
        super().done(r)


def default_log_file() -> Path:
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
    return Path(base) / "SSTVMax" / "sstvmax_log.adi"


def log_file() -> Path:
    return Path(QSettings().value("log/file", "") or default_log_file())


def default_pictures_dir() -> Path:
    """Pictures\\SSTVMax: easy to find, and kept apart from the program so
    uninstalling or upgrading never touches received pictures."""
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation)
    return Path(base) / "SSTVMax"


def history_dir() -> Path:
    d = Path(QSettings().value("rx/folder", "") or default_pictures_dir())
    d.mkdir(parents=True, exist_ok=True)
    return d


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"SSTVMax {__version__}")
        self.settings = QSettings()
        self.rx: RxWorker | None = None
        self.tx: TxWorker | None = None
        self.ptt = Ptt()
        self.source_image: Image.Image | None = None
        self.fit_image: Image.Image | None = None    # picture cropped/fitted to the mode
        self.tx_image: Image.Image | None = None     # ...with the text overlay
        self.qso_start: datetime | None = None
        self.dx_info = None                            # QrzInfo for the DX call
        self.inset_image: Image.Image | None = None    # their picture, shown in mine
        self.rx_shown: Image.Image | None = None       # picture in the Receive view
        self._qrz: QrzClient | None = None
        self._qrz_workers: set = set()
        self._history_shown: str | None = None       # saved picture now in the Receive view
        self.cat_cfg = CatConfig.from_json(self.settings.value("cat/config", ""))
        self.cat: CatPoller | None = None
        self._cat_finder: CatFinder | None = None
        self._cat_text = ""                          # last frequency CAT put in the Freq box
        self._scan_timer = QTimer(self)               # moves the transmit progress line
        self._scan_timer.setInterval(33)
        self._scan_timer.timeout.connect(self._update_scan_line)
        self._scan_timing = None                       # (start, vis_s, line_s, height)
        self._rx_clear_timer = QTimer(self)            # back to "Listening" after a picture
        self._rx_clear_timer.setSingleShot(True)
        self._rx_clear_timer.setInterval(5000)
        self._rx_clear_timer.timeout.connect(self._rx_back_to_listening)
        self._play_start: float | None = None

        central = QWidget()
        root = QVBoxLayout(central)
        root.addWidget(self._build_radio_box())

        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(self._build_rx_box())
        split.addWidget(self._build_tx_box())
        split.setChildrenCollapsible(False)
        split.setSizes([1, 1])

        bottom = QWidget()
        bl = QVBoxLayout(bottom)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.addWidget(self._build_qso_box())
        wf_row = QHBoxLayout()
        self.waterfall = Waterfall()
        self.meter = LevelMeter()
        wf_row.addWidget(self.waterfall, 1)
        wf_row.addWidget(self.meter)
        bl.addLayout(wf_row, 1)

        # drag the divider to trade picture size for waterfall height
        self.vsplit = QSplitter(Qt.Orientation.Vertical)
        self.vsplit.addWidget(split)
        self.vsplit.addWidget(bottom)
        self.vsplit.setChildrenCollapsible(False)
        self.vsplit.setStretchFactor(0, 1)
        self.vsplit.setStretchFactor(1, 0)
        root.addWidget(self.vsplit, 1)
        self.setCentralWidget(central)
        lb_about = QLabel('<a href="#">About</a>')
        lb_about.setToolTip("Version, license and source code")
        lb_about.linkActivated.connect(lambda _: self.show_about())
        self.statusBar().addPermanentWidget(lb_about)
        self._restore_geometry()

        self.refresh_devices(first_time=True)
        self._load_history()
        last = self.settings.value("tx/last_image", "")
        if last and Path(last).exists():
            self.load_tx_image(last)
        self.start_rx()
        self.start_cat(tune=True)

    # ------------------------------------------------------------ layout
    def _build_radio_box(self) -> QGroupBox:
        box = QGroupBox("Radio")
        g = QGridLayout(box)
        self.cb_in, self.cb_out = QComboBox(), QComboBox()
        self.cb_ptt, self.cb_port = QComboBox(), QComboBox()
        self.cb_ptt.addItems(PTT_METHODS)
        for cb in (self.cb_in, self.cb_out, self.cb_port):
            cb.setMinimumWidth(140)
            cb.setMinimumContentsLength(14)
            cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        g.setVerticalSpacing(4)
        g.addWidget(QLabel("Audio in"), 0, 0)
        g.addWidget(self.cb_in, 0, 1)
        g.addWidget(QLabel("Audio out"), 0, 2)
        g.addWidget(self.cb_out, 0, 3)
        g.addWidget(QLabel("PTT"), 1, 0)
        ptt = QHBoxLayout()
        ptt.addWidget(self.cb_ptt)
        ptt.addWidget(QLabel("port"))
        ptt.addWidget(self.cb_port, 1)
        g.addLayout(ptt, 1, 1, 1, 3)
        b_refresh = QPushButton("Refresh")
        b_refresh.setToolTip("Look again for sound devices and serial ports")
        b_refresh.clicked.connect(lambda: self.refresh_devices())
        b_detect = QPushButton("Find my radio")
        b_detect.setToolTip("Pick the devices that look like a radio's USB connection")
        b_detect.clicked.connect(self.detect_radio)
        g.addWidget(b_refresh, 0, 8)
        g.addWidget(b_detect, 1, 8)
        b_cat = QPushButton("CAT…")
        b_cat.setToolTip("Read the frequency from the radio, so the Freq box follows the VFO")
        b_cat.clicked.connect(self.cat_settings)
        g.addWidget(b_cat, 0, 9)
        self.ed_mycall, self.ed_mygrid = QLineEdit(), QLineEdit()
        self.ed_mycall.setPlaceholderText("e.g. KC1VXV")
        self.ed_mygrid.setPlaceholderText("e.g. FN42")
        self.ed_mycall.setText(self.settings.value("op/call", ""))
        self.ed_mygrid.setText(self.settings.value("op/grid", ""))
        self.ed_mycall.textEdited.connect(lambda t: self._upper(self.ed_mycall, "op/call"))
        self.ed_mygrid.textEdited.connect(lambda t: self._save_text(self.ed_mygrid, "op/grid"))
        self.ed_mycall.setMaximumWidth(120)
        self.ed_mygrid.setMaximumWidth(80)
        g.addWidget(QLabel("My call"), 0, 4)
        g.addWidget(self.ed_mycall, 0, 5)
        g.addWidget(QLabel("My grid"), 0, 6)
        g.addWidget(self.ed_mygrid, 0, 7)
        self.cb_license = QComboBox()
        self.cb_license.addItems(CLASSES)
        self.cb_license.setCurrentText(self.settings.value("op/license", "General"))
        self.cb_license.setToolTip("US license class: Transmit warns if the frequency is outside "
                                   "your privileges. Choose “Not US” to turn the check off.")
        self.cb_license.currentTextChanged.connect(self._license_changed)
        g.addWidget(QLabel("License"), 1, 4)
        g.addWidget(self.cb_license, 1, 5, 1, 3)
        g.setColumnStretch(1, 1)
        g.setColumnStretch(3, 1)

        self.cb_in.currentIndexChanged.connect(self._input_changed)
        self.cb_out.currentIndexChanged.connect(self._save_radio)
        self.cb_ptt.currentIndexChanged.connect(self._save_radio)
        self.cb_port.currentIndexChanged.connect(self._save_radio)
        return box

    def _build_rx_box(self) -> QGroupBox:
        box = QGroupBox("Receive")
        v = QVBoxLayout(box)
        self.rx_view = ImageView("Listening for SSTV…")
        self.rx_view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.rx_view.customContextMenuRequested.connect(self._rx_view_menu)
        pics = QHBoxLayout()
        pics.addWidget(self.rx_view, 1)
        # saved pictures: a narrow column beside the picture, newest at the top
        self.history = QListWidget()
        self.history.setViewMode(QListWidget.ViewMode.IconMode)
        self.history.setFlow(QListWidget.Flow.TopToBottom)
        self.history.setWrapping(False)
        self.history.setIconSize(QSize(80, 64))
        self.history.setFixedWidth(108)
        self.history.setMovement(QListWidget.Movement.Static)
        self.history.setToolTip("Saved pictures: click one to view it. Right-click to put it "
                                "on your picture or delete it (Ctrl/Shift-click picks several; "
                                "Delete key works too)")
        self.history.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        del_act = QAction("Delete", self.history)
        del_act.setShortcut(QKeySequence.StandardKey.Delete)
        del_act.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        del_act.triggered.connect(lambda: self.delete_history(self.history.selectedItems()))
        self.history.addAction(del_act)
        self.history.itemClicked.connect(self._history_clicked)
        self.history.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.history.customContextMenuRequested.connect(self._history_menu)
        pics.addWidget(self.history)
        v.addLayout(pics, 1)
        self.rx_status = ElidedLabel("Listening", Qt.TextElideMode.ElideRight)
        v.addWidget(self.rx_status)
        row = QHBoxLayout()
        b_clear = QPushButton("Clear")
        b_clear.setToolTip("Clear the receive picture (saved pictures are kept)")
        b_clear.clicked.connect(self.clear_rx)
        b_audio = QPushButton("Save audio")
        b_audio.setToolTip("Save the last 5 minutes of receive audio as a WAV file\n"
                           "(handy when a picture didn't decode)")
        b_audio.clicked.connect(self.save_rx_audio)
        b_folder = QPushButton("Open folder")
        b_folder.setToolTip("Open the folder where received pictures are saved")
        b_folder.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(history_dir()))))
        b_change = QPushButton("Change…")
        b_change.setToolTip("Choose where received pictures are saved")
        b_change.clicked.connect(self.choose_pictures_folder)
        self.lb_folder = ElidedLabel()
        self.lb_folder.setStyleSheet("color:#666;")
        self.lb_folder.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._show_folder()
        row.addWidget(b_clear)
        row.addWidget(b_audio)
        row.addSpacing(12)
        row.addWidget(QLabel("Saved to:"))
        row.addWidget(self.lb_folder, 1)
        row.addWidget(b_folder)
        row.addWidget(b_change)
        v.addLayout(row)
        return box

    def _build_tx_box(self) -> QGroupBox:
        box = QGroupBox("Transmit")
        v = QVBoxLayout(box)
        self.tx_view = DropImageView("Drop a picture here\nor click “Choose picture…”")
        self.tx_view.file_dropped.connect(self.load_tx_image)
        v.addWidget(self.tx_view, 1)

        row = QHBoxLayout()
        b_open = QPushButton("Choose picture…")
        b_open.clicked.connect(self.choose_image)
        self.cb_mode = QComboBox()
        for key, m in MODES.items():
            self.cb_mode.addItem(m.name, key)
        self.cb_fit = QComboBox()
        self.cb_fit.addItem("Crop to fill", "crop")
        self.cb_fit.addItem("Fit whole picture", "letterbox")
        self._select_data(self.cb_mode, self.settings.value("tx/mode", "martin1"))
        self._select_data(self.cb_fit, self.settings.value("tx/fit", "crop"))
        self.cb_mode.currentIndexChanged.connect(self._tx_options_changed)
        self.cb_fit.currentIndexChanged.connect(self._tx_options_changed)
        row.addWidget(b_open)
        row.addStretch(1)
        row.addWidget(QLabel("Mode"))
        row.addWidget(self.cb_mode)
        row.addWidget(self.cb_fit)
        v.addLayout(row)

        ov = QGridLayout()
        ov.setVerticalSpacing(3)
        self.cb_preset = QComboBox()
        self.cb_preset.addItems(list(PRESETS))
        self.cb_preset.setToolTip("Text to put on the picture. Each preset remembers your edits.")
        self.ed_top, self.ed_middle, self.ed_bottom = QLineEdit(), QLineEdit(), QLineEdit()
        tip = ("Placeholders: " + " ".join("{" + m + "}" for m in MACROS)
               + "\n{DX_NAME}, {DX_QTH} and {DX_GRID} come from QRZ.com (QRZ… button)")
        for ed, where in ((self.ed_top, "Top"), (self.ed_middle, "Middle"),
                          (self.ed_bottom, "Bottom")):
            ed.setToolTip(tip if where != "Middle" else
                          "Optional line across the middle of the picture, e.g. {MY_CALL} "
                          "again, so a picture that fades partway still shows your call.\n" + tip)
            ed.setPlaceholderText(f"{where} line" + (" (optional)" if where == "Middle" else ""))
        b_reset = QPushButton("Reset")
        b_reset.setToolTip("Put this preset's text back to the original")
        b_reset.clicked.connect(self._reset_preset)
        ov.addWidget(QLabel("Text"), 0, 0)
        ov.addWidget(self.cb_preset, 0, 1)
        ov.addWidget(self.ed_top, 0, 2)
        ov.addWidget(b_reset, 0, 3)
        self.cb_inset = QComboBox()
        self.cb_inset.addItem("No inset", "")
        for c in INSET_CORNERS:
            self.cb_inset.addItem("Inset " + c, c)
        self.cb_inset.setToolTip("Put a received picture in a corner of yours: right-click a "
                                 "received picture (or one in the history) and choose "
                                 "“Put on my picture”. Clear or Log QSO removes it.")
        self.cb_inset.currentIndexChanged.connect(self._inset_changed)
        ov.addWidget(self.cb_inset, 1, 3)
        ov.addWidget(self.ed_middle, 1, 2)
        ov.addWidget(self.ed_bottom, 2, 2)
        ov.setColumnStretch(2, 1)
        v.addLayout(ov)
        self._select_text(self.cb_preset, self.settings.value("tx/preset", "CQ"))
        self._load_preset()
        self.cb_preset.currentIndexChanged.connect(self._preset_changed)
        for ed in (self.ed_top, self.ed_middle, self.ed_bottom):
            ed.textEdited.connect(self._overlay_edited)


        # TX level in dB (slider units are 0.5 dB) so the low end has fine control
        self.sl_gain = QSlider(Qt.Orientation.Horizontal)
        self.sl_gain.setRange(int(LEVEL_MIN_DB * 2), 0)
        self.sl_gain.setSingleStep(1)
        self.sl_gain.setPageStep(6)
        self.sl_gain.setValue(int(round(self._saved_level_db() * 2)))
        self.sl_gain.setToolTip("Transmit audio level; works while transmitting. During Tune, raise it "
                                "until the radio's power (Po) stops rising and ALC just starts to "
                                "move, then back off a little. Arrow keys step 0.5 dB.")
        self.lb_gain = QLabel()
        self.lb_gain.setMinimumWidth(52)
        self.sl_gain.valueChanged.connect(self._gain_changed)
        self._gain_changed(self.sl_gain.value())
        self.sl_gain.setMinimumWidth(60)

        row = QHBoxLayout()
        self.b_tune = QPushButton("Tune")
        self.b_tune.setToolTip(f"Key the radio for {TUNE_SECONDS} s, stepping through the tones a "
                               "picture uses (1200–2300 Hz), to set the TX audio level")
        self.b_tune.clicked.connect(self.tune)
        self.b_tx = QPushButton("Transmit")
        self.b_tx.setStyleSheet("font-weight:bold; padding:6px 18px;")
        self.b_tx.clicked.connect(self.transmit)
        self.b_stop = QPushButton("Stop")
        self.b_stop.setEnabled(False)
        self.b_stop.clicked.connect(self.stop_tx)
        row.addWidget(self.b_tune)
        row.addWidget(QLabel("Level"))
        row.addWidget(self.sl_gain, 1)
        row.addWidget(self.lb_gain)
        row.addSpacing(8)
        row.addWidget(self.b_tx)
        row.addWidget(self.b_stop)
        v.addLayout(row)
        self.tx_progress = QProgressBar()
        self.tx_progress.setRange(0, 1000)
        self.tx_progress.setTextVisible(False)
        self.tx_progress.setFixedHeight(6)
        v.addWidget(self.tx_progress)
        return box

    def _build_qso_box(self) -> QGroupBox:
        box = QGroupBox("Contact")
        outer = QVBoxLayout(box)
        outer.setSpacing(4)
        top, h = QHBoxLayout(), QHBoxLayout()
        outer.addLayout(top)
        outer.addLayout(h)
        self.ed_dx = QLineEdit()
        self.ed_dx.setPlaceholderText("Call read off their picture")
        self.ed_dx.setMinimumWidth(160)
        self.ed_dx.setStyleSheet("font-size:15px; font-weight:bold;")
        self.ed_dx.textEdited.connect(self._dx_edited)
        self.lb_dx_info = ElidedLabel()
        self.lb_dx_info.setStyleSheet("color:#555;")
        self.lb_dx_info.setMinimumWidth(80)
        self._qrz_timer = QTimer(self)
        self._qrz_timer.setSingleShot(True)
        self._qrz_timer.setInterval(700)
        self._qrz_timer.timeout.connect(self._qrz_lookup)
        self.ed_rst_s, self.ed_rst_r = QLineEdit("595"), QLineEdit("595")
        for ed in (self.ed_rst_s, self.ed_rst_r):
            ed.setFixedWidth(50)
            ed.textEdited.connect(lambda _: self._update_overlay())
        self.cb_freq = QComboBox()
        self.cb_freq.setEditable(True)
        self._fill_freqs()
        self.cb_freq.setCurrentText(self._sstv_freq())
        self.cb_freq.setMinimumContentsLength(11)  # don't widen the window for "(listen only)"
        self.cb_freq.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cb_freq.setToolTip("Dial frequency in MHz, USB (type any value). With CAT… set up "
                                "it follows the radio by itself.")
        self.cb_freq.currentTextChanged.connect(self._freq_changed)
        self.cb_freq.activated.connect(lambda _: self._freq_picked())          # from the list
        self.cb_freq.lineEdit().returnPressed.connect(self._freq_picked)        # typed + Enter
        self.lb_band = QLabel()
        self.ed_pwr = QLineEdit(self.settings.value("qso/power", ""))
        self.ed_pwr.setFixedWidth(50)
        self.ed_pwr.setPlaceholderText("W")
        self.ed_pwr.setToolTip("Your transmit power in watts, for the log (ADIF TX_PWR) and "
                               "{MY_PWR} on pictures. Kept until you change it.")
        self.ed_pwr.textEdited.connect(self._pwr_edited)
        b_log = QPushButton("Log QSO")
        b_log.setStyleSheet("font-weight:bold; padding:4px 14px;")
        b_log.clicked.connect(self.log_qso)
        b_clear = QPushButton("Clear")
        b_clear.clicked.connect(self.clear_qso)
        b_logdir = QPushButton("Open log folder")
        b_logdir.setToolTip("The log is an ADIF file you can upload to QRZ or import into HAMRS")
        b_logdir.clicked.connect(lambda: QDesktopServices.openUrl(
            QUrl.fromLocalFile(str(self._ensure_log_dir()))))
        top.addWidget(QLabel("DX call"))
        top.addWidget(self.ed_dx)
        top.addWidget(self.lb_dx_info, 1)
        b_qrz = QPushButton("QRZ…")
        b_qrz.setToolTip("Your QRZ.com login, to look up the other station's name and location, "
                         "and optional upload of each logged contact to your QRZ logbook")
        b_qrz.clicked.connect(self.qrz_settings)
        top.addWidget(b_qrz)
        h.addWidget(QLabel("RST sent"))
        h.addWidget(self.ed_rst_s)
        h.addWidget(QLabel("rcvd"))
        h.addWidget(self.ed_rst_r)
        h.addWidget(QLabel("Freq MHz"))
        h.addWidget(self.cb_freq)
        h.addWidget(self.lb_band)
        self.lb_cat = QLabel()
        self.lb_cat.setVisible(False)
        h.addWidget(self.lb_cat)
        h.addSpacing(8)
        h.addWidget(QLabel("Power W"))
        h.addWidget(self.ed_pwr)
        h.addStretch(1)
        h.addWidget(b_clear)
        h.addWidget(b_log)
        h.addWidget(b_logdir)
        self._freq_changed(self.cb_freq.currentText())
        return box

    # ------------------------------------------------------------ station / contact
    def _save_text(self, ed: QLineEdit, key: str):
        self.settings.setValue(key, ed.text().strip())
        self._update_overlay()

    def _upper(self, ed: QLineEdit, key: str | None = None):
        pos = ed.cursorPosition()
        ed.setText(ed.text().upper())
        ed.setCursorPosition(pos)
        if key:
            self._save_text(ed, key)

    def _dx_edited(self, _):
        self._upper(self.ed_dx)
        has = bool(self.ed_dx.text().strip())
        if has and self.qso_start is None:
            self.qso_start = datetime.now(timezone.utc)
            if self.cb_preset.currentText() == "CQ":
                self._select_text(self.cb_preset, "Reply")   # answering someone
        if not has:
            self.qso_start = None
        self._set_dx_info(None)
        if looks_like_call(self.ed_dx.text()) and self._qrz_client() is not None:
            self.lb_dx_info.setText("…")
            self._qrz_timer.start()
        self._update_overlay()

    @property
    def license_class(self) -> str:
        return self.cb_license.currentText()

    def _fill_freqs(self):
        cur = self.cb_freq.currentText()
        self.cb_freq.blockSignals(True)
        self.cb_freq.clear()
        for f in SSTV_FREQS:
            label = f"{f}  (listen only)" if listen_only(parse_mhz(f), self.license_class) else f
            self.cb_freq.addItem(label)
        if cur:
            mhz = parse_mhz(cur)
            match = next((i for i in range(self.cb_freq.count())
                          if parse_mhz(self.cb_freq.itemText(i)) == mhz), -1)
            if match >= 0:
                self.cb_freq.setCurrentIndex(match)
            else:
                self.cb_freq.setCurrentText(cur)
        self.cb_freq.blockSignals(False)

    def _license_changed(self, cls: str):
        self.settings.setValue("op/license", cls)
        self._fill_freqs()
        self._freq_changed(self.cb_freq.currentText())

    def _sstv_freq(self) -> str:
        """The frequency last used for SSTV in SSTVMax: picked from the list or typed,
        or where a picture was received or sent (not wherever the VFO wandered)."""
        return self.settings.value("qso/sstv_freq", "") or self.settings.value("qso/freq", "14.230")

    def _remember_sstv_freq(self):
        text = self.cb_freq.currentText().split("(")[0].strip()
        if parse_mhz(text):
            self.settings.setValue("qso/sstv_freq", text)

    def _freq_picked(self):
        self._remember_sstv_freq()
        if self.cat is not None and self.cat_cfg.tune and self.tx is None:
            mhz = parse_mhz(self.cb_freq.currentText())
            if mhz:
                self.cat.tune(round(mhz * 1e6))

    def _freq_changed(self, text: str):
        self.settings.setValue("qso/freq", text)
        mhz = parse_mhz(text)
        band = band_for(mhz)
        if listen_only(mhz, self.license_class):
            self.lb_band.setText(f"{band}  listen only".strip())
            self.lb_band.setToolTip(f"Outside {self.license_class} privileges for SSTV")
            self.lb_band.setStyleSheet("color:#c33; font-weight:bold;")
        else:
            self.lb_band.setText(band)
            self.lb_band.setToolTip("")
            self.lb_band.setStyleSheet("")
        self._update_overlay()

    # ------------------------------------------------------------ pre-transmit checks
    def _check_frequency(self) -> bool:
        ok, why = can_transmit(parse_mhz(self.cb_freq.currentText()), self.license_class)
        if ok:
            return True
        r = QMessageBox.warning(
            self, "Outside your privileges?",
            why + "\n\nSSTVMax only knows what's in the Freq box, so check that it matches the "
            "radio.\n\nTransmit anyway?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        return r == QMessageBox.StandardButton.Yes

    def _check_station_id(self, text: str) -> bool:
        call = self.ed_mycall.text().strip().upper()
        if call and call in text.upper():
            return True
        why = ("“My call” is empty, so your call won't be on the picture."
               if not call else f"The text on the picture doesn't include your call ({call}).")
        r = QMessageBox.warning(
            self, "No station ID",
            why + "\n\nYour call on the picture is your station ID. Transmit anyway?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        return r == QMessageBox.StandardButton.Yes

    def first_run_check(self):
        """On first run (no call saved yet), ask for call, grid and license class."""
        if self.ed_mycall.text().strip():
            return
        d = StationDialog(self, "", self.ed_mygrid.text(), self.license_class)
        if d.exec() == QDialog.DialogCode.Accepted:
            self.ed_mycall.setText(d.ed_call.text().strip().upper())
            self.ed_mygrid.setText(d.ed_grid.text().strip())
            self.settings.setValue("op/call", self.ed_mycall.text())
            self.settings.setValue("op/grid", self.ed_mygrid.text())
            self.cb_license.setCurrentText(d.cb_cls.currentText())
            self._update_overlay()

    def _macro_values(self) -> dict:
        get = lambda name: getattr(self, name).text().strip() if hasattr(self, name) else ""
        freq = parse_mhz(self.cb_freq.currentText()) if hasattr(self, "cb_freq") else None
        return {
            "MY_CALL": get("ed_mycall").upper(),
            "MY_GRID": get("ed_mygrid"),
            "DX_CALL": get("ed_dx").upper(),
            "DX_NAME": self.dx_info.name if self.dx_info else "",
            "DX_QTH": self.dx_info.qth if self.dx_info else "",
            "DX_GRID": self.dx_info.grid if self.dx_info else "",
            "RST_SENT": get("ed_rst_s"),
            "RST_RCVD": get("ed_rst_r"),
            "FREQ": f"{freq:.3f}" if freq else "",
            "BAND": band_for(freq),
            "MODE": self.tx_mode.name if hasattr(self, "cb_mode") else "",
            "MY_PWR": self._power(),
        }

    def _power(self) -> str:
        """The Power box as a plain number of watts: '50 W' -> '50'; '' if not a number."""
        if not hasattr(self, "ed_pwr"):
            return ""
        t = self.ed_pwr.text().strip().lower().removesuffix("w").strip().replace(",", ".")
        try:
            return t if float(t) > 0 else ""
        except ValueError:
            return ""

    def _pwr_edited(self, text: str):
        self.settings.setValue("qso/power", text.strip())
        self._update_overlay()

    def show_about(self):
        QMessageBox.about(
            self, "About SSTVMax",
            f"<h3>SSTVMax {__version__}</h3>"
            "<p>Slow-scan television for amateur radio.</p>"
            f"<p>{COPYRIGHT}</p>"
            "<p>SSTVMax is free software: you can redistribute it and/or modify it under the "
            "terms of the GNU General Public License as published by the Free Software "
            "Foundation, either version 3 of the License, or (at your option) any later "
            "version. It comes with ABSOLUTELY NO WARRANTY. See the "
            '<a href="https://www.gnu.org/licenses/gpl-3.0.html">GNU GPL</a> for details.</p>'
            f'<p>Source code: <a href="{SOURCE_URL}">{SOURCE_URL}</a></p>'
            "<p>Built with Qt (LGPL), NumPy, SciPy, Pillow, PortAudio, pyserial.</p>")

    # ------------------------------------------------------------ QRZ lookup
    def _qrz_client(self) -> QrzClient | None:
        user = self.settings.value("qrz/user", "")
        pw = unprotect(self.settings.value("qrz/pass", ""))
        if not user or not pw:
            return None
        if self._qrz is None or (self._qrz.username, self._qrz.password) != (user, pw):
            self._qrz = QrzClient(user, pw)
        return self._qrz

    def qrz_settings(self):
        d = QrzDialog(self, self.settings.value("qrz/user", ""),
                      unprotect(self.settings.value("qrz/pass", "")),
                      unprotect(self.settings.value("qrz/logbook_key", "")),
                      self.settings.value("qrz/upload", False, type=bool))
        if d.exec() != QDialog.DialogCode.Accepted:
            return
        self._qrz = None
        if d.removed:
            for k in ("qrz/pass", "qrz/logbook_key"):
                forget(self.settings.value(k, ""))
            for k in ("qrz/user", "qrz/pass", "qrz/logbook_key", "qrz/upload"):
                self.settings.remove(k)
            self._set_dx_info(None)
            self.statusBar().showMessage("QRZ login removed from this computer", 8000)
            return
        self.settings.setValue("qrz/user", d.ed_user.text().strip())
        self.settings.setValue("qrz/pass", protect(d.ed_pass.text(), "qrz/pass"))
        key = d.ed_key.text().strip()
        self.settings.setValue("qrz/logbook_key", protect(key, "qrz/logbook_key"))
        self.settings.setValue("qrz/upload", bool(key) and d.cb_upload.isChecked())
        if looks_like_call(self.ed_dx.text()):
            self._qrz_lookup()

    def _qrz_logbook(self) -> QrzLogbook | None:
        if not self.settings.value("qrz/upload", False, type=bool):
            return None
        key = unprotect(self.settings.value("qrz/logbook_key", ""))
        return QrzLogbook(key) if key else None

    def _upload_qso(self, q: Qso):
        book = self._qrz_logbook()
        if book is None:
            return
        w = QrzUploadWorker(book, q.call, adif_record(q))
        w.done.connect(self._upload_done)
        w.finished.connect(lambda: self._qrz_workers.discard(w))
        self._qrz_workers.add(w)
        w.start()

    def _upload_done(self, call: str, ok: bool, msg: str):
        if ok:
            text = (f"QRZ logbook: {call} added" if msg == "added"
                    else f"QRZ logbook: {call} was already there")
            self.statusBar().showMessage(text, 15000)
        else:
            QMessageBox.warning(self, "QRZ logbook",
                                f"Couldn't add {call} to your QRZ logbook:\n\n{msg}\n\n"
                                f"It is saved in your SSTVMax log, so you can import that "
                                f"file into QRZ instead.")

    def _qrz_lookup(self):
        call = self.ed_dx.text().strip().upper()
        client = self._qrz_client()
        if client is None or not looks_like_call(call):
            return
        w = QrzWorker(client, call)
        w.result.connect(self._qrz_result)
        w.finished.connect(lambda: self._qrz_workers.discard(w))
        self._qrz_workers.add(w)
        w.start()

    def _qrz_result(self, call: str, info, err: str):
        if call != self.ed_dx.text().strip().upper():
            return                                   # the call was changed meanwhile
        if info is None:
            self.lb_dx_info.setText(err)
            self.lb_dx_info.setToolTip(err)
            return
        self._set_dx_info(info)

    def _set_dx_info(self, info):
        self.dx_info = info
        self.lb_dx_info.setText(info.summary() if info else "")
        self.lb_dx_info.setToolTip(info.summary() if info else "")
        self._update_overlay()

    # ------------------------------------------------------------ inset
    def _history_menu(self, pos):
        item = self.history.itemAt(pos)
        if item is None:
            return
        if not item.isSelected():                    # right-click on another picture: just that one
            self.history.clearSelection()
            item.setSelected(True)
        items = self.history.selectedItems()
        m = QMenu(self)
        if len(items) == 1:
            path = item.data(Qt.ItemDataRole.UserRole)
            m.addAction("Put on my picture", lambda: self.set_inset(Image.open(path)))
            m.addSeparator()
        m.addAction("Delete" if len(items) == 1 else f"Delete {len(items)} pictures",
                    lambda: self.delete_history(items))
        m.exec(self.history.viewport().mapToGlobal(pos))

    def delete_history(self, items):
        """Move saved pictures (and their audio) to the Recycle Bin."""
        moved, failed = 0, []
        for item in list(items):
            png = Path(item.data(Qt.ItemDataRole.UserRole))
            ok = True
            for f in (png, png.with_suffix(".wav")):
                if f.exists() and not QFile.moveToTrash(str(f)):
                    ok = False
            if not ok:
                failed.append(png.name)
                continue
            if self._history_shown == str(png):
                self.clear_rx()
            self.history.takeItem(self.history.row(item))
            moved += 1
        if moved:
            self.statusBar().showMessage(
                f"Moved {moved} picture{'s' if moved != 1 else ''} to the Recycle Bin", 8000)
        if failed:
            QMessageBox.warning(self, "Delete", "Couldn't move these to the Recycle Bin:\n"
                                + "\n".join(failed))

    def _rx_view_menu(self, pos):
        if self.rx_shown is None:
            return
        img = self.rx_shown.copy()
        m = QMenu(self)
        m.addAction("Put on my picture", lambda: self.set_inset(img))
        m.exec(self.rx_view.mapToGlobal(pos))

    def set_inset(self, img: Image.Image):
        img.load()
        self.inset_image = img
        if not self.cb_inset.currentData():
            corner = self.settings.value("tx/inset_corner", INSET_CORNERS[0])
            self._select_data(self.cb_inset, corner if corner in INSET_CORNERS else INSET_CORNERS[0])
        self._update_overlay()

    def _inset_changed(self, *_):
        corner = self.cb_inset.currentData()
        if corner:
            self.settings.setValue("tx/inset_corner", corner)
            if self.inset_image is None:
                self.statusBar().showMessage("Right-click a received picture and choose "
                                             "“Put on my picture”", 8000)
        else:
            self.inset_image = None
        self._update_overlay()

    def clear_inset(self):
        self.inset_image = None
        self.cb_inset.setCurrentIndex(0)

    def _ensure_log_dir(self) -> Path:
        d = log_file().parent
        d.mkdir(parents=True, exist_ok=True)
        return d

    def log_qso(self):
        call = self.ed_dx.text().strip().upper()
        if not call:
            QMessageBox.information(self, "Log QSO", "Type the other station's call first.")
            return
        now = datetime.now(timezone.utc)
        q = Qso(call=call, time_on=self.qso_start or now, time_off=now,
                freq_mhz=parse_mhz(self.cb_freq.currentText()), sstv_mode=self.tx_mode.name,
                rst_sent=self.ed_rst_s.text().strip(), rst_rcvd=self.ed_rst_r.text().strip(),
                my_call=self.ed_mycall.text().strip().upper(), my_grid=self.ed_mygrid.text().strip(),
                tx_pwr=self._power())
        if self.dx_info and self.dx_info.call == call:
            q.name, q.qth, q.grid = self.dx_info.full_name, self.dx_info.qth, self.dx_info.grid
        try:
            append_qso(log_file(), q)
        except OSError as e:
            QMessageBox.warning(self, "Log QSO", f"Couldn't write the log:\n{log_file()}\n\n{e}")
            return
        sending = self._qrz_logbook() is not None
        self.statusBar().showMessage(f"Logged {call} on {band_for(q.freq_mhz) or 'unknown band'} "
                                     f"→ {log_file()}" + ("  ·  sending to QRZ logbook…"
                                                         if sending else ""), 10000)
        self._upload_qso(q)
        self.clear_qso()

    def clear_qso(self):
        self.ed_dx.clear()
        self._set_dx_info(None)
        self.clear_inset()
        self.ed_rst_s.setText("595")
        self.ed_rst_r.setText("595")
        self.qso_start = None
        self._select_text(self.cb_preset, "CQ")
        self._update_overlay()

    # ------------------------------------------------------------ text overlay
    def _preset_key(self) -> str:
        return f"overlay/{self.cb_preset.currentText()}"

    def _load_preset(self):
        top, bottom = PRESETS[self.cb_preset.currentText()]
        self.ed_top.setText(self.settings.value(self._preset_key() + "/top", top))
        self.ed_middle.setText(self.settings.value(self._preset_key() + "/middle", ""))
        self.ed_bottom.setText(self.settings.value(self._preset_key() + "/bottom", bottom))

    def _preset_changed(self, *_):
        self.settings.setValue("tx/preset", self.cb_preset.currentText())
        self._load_preset()
        self._update_overlay()

    def _reset_preset(self):
        self.settings.remove(self._preset_key())
        self._load_preset()
        self._update_overlay()

    def _overlay_edited(self, *_):
        self.settings.setValue(self._preset_key() + "/top", self.ed_top.text())
        self.settings.setValue(self._preset_key() + "/middle", self.ed_middle.text())
        self.settings.setValue(self._preset_key() + "/bottom", self.ed_bottom.text())
        self._update_overlay()

    def _update_overlay(self):
        if self.fit_image is None or not hasattr(self, "ed_top"):
            return
        v = self._macro_values()
        corner = self.cb_inset.currentData() if hasattr(self, "cb_inset") else ""
        inset = self.inset_image if corner else None
        self.tx_image = render(self.fit_image, expand(self.ed_top.text(), v),
                               expand(self.ed_bottom.text(), v), inset, corner or "bottom left",
                               middle=expand(self.ed_middle.text(), v))
        self.tx_view.set_image(self.tx_image)

    # ------------------------------------------------------------ devices
    @staticmethod
    def _select_data(cb: QComboBox, value) -> bool:
        i = cb.findData(value)
        if i >= 0:
            cb.setCurrentIndex(i)
        return i >= 0

    @staticmethod
    def _select_text(cb: QComboBox, text: str) -> bool:
        i = cb.findText(text)
        if i >= 0:
            cb.setCurrentIndex(i)
        return i >= 0

    def refresh_devices(self, first_time: bool = False):
        ins, outs = list_audio_devices()
        ports = list_serial_ports()
        self._loading = True
        for cb, items in ((self.cb_in, ins), (self.cb_out, outs)):
            cb.blockSignals(True)
            cb.clear()
            for d in items:
                cb.addItem(d.name, d.index)
            cb.blockSignals(False)
        self.cb_port.blockSignals(True)
        self.cb_port.clear()
        self.cb_port.addItem("(none)", "")
        for p in ports:
            self.cb_port.addItem(str(p), p.device)
        self.cb_port.blockSignals(False)

        s = self.settings
        found_in = self._select_text(self.cb_in, s.value("radio/audio_in", ""))
        found_out = self._select_text(self.cb_out, s.value("radio/audio_out", ""))
        self._select_text(self.cb_ptt, s.value("radio/ptt", "RTS"))
        saved_port = s.value("radio/port", "")
        found_port = bool(saved_port) and self._select_data(self.cb_port, saved_port)
        if first_time and not (found_in and found_out and found_port):
            self.detect_radio(quiet=True)
        self._loading = False
        self._save_radio()
        if not first_time:
            self.start_rx()

    def detect_radio(self, quiet: bool = False):
        ins, outs = list_audio_devices()
        ports = list_serial_ports()
        a_in, a_out, port = guess_radio_audio(ins), guess_radio_audio(outs), guess_ptt_port(ports)
        if a_in:
            self._select_data(self.cb_in, a_in.index)
        if a_out:
            self._select_data(self.cb_out, a_out.index)
        if port:
            self._select_data(self.cb_port, port.device)
        found = [x for x in (a_in and f"input: {a_in.name}", a_out and f"output: {a_out.name}",
                             port and f"PTT port: {port}") if x]
        self._save_radio()
        if not quiet and self._cat_finder is None and self.tx is None:
            if self.cat is not None and self.cat.connected:
                found.append(f"CAT: {self.cat_cfg.describe()}")
            else:
                # look for CAT too (radio-like ports only), then report everything
                self.stop_cat()
                self._detect_found = found
                f = self._cat_finder = CatFinder(ports)
                f.progress.connect(lambda m: self.statusBar().showMessage("Find my radio: " + m))
                f.found.connect(self._detect_cat_found)
                f.start()
                return
        self._report_detect(found, quiet)

    def _detect_cat_found(self, cfg, notes):
        self._cat_finder.wait(1000)
        self._cat_finder = None
        found = self._detect_found
        if cfg is not None:
            self.set_cat(cfg)
            found.append(f"CAT: {cfg.describe()}")
        else:
            found.append("CAT: no radio answered" + (f" ({'; '.join(notes)})" if notes else "")
                         + ". The CAT… button has more choices.")
            self.start_cat()                     # whatever was set before
        self.statusBar().clearMessage()
        self._report_detect(found, quiet=False)

    def _report_detect(self, found: list, quiet: bool):
        if not quiet:
            if found:
                QMessageBox.information(self, "Find my radio",
                                        "Picked the devices that look like your radio:\n\n"
                                        + "\n".join(found)
                                        + "\n\nCheck them, then press Tune to test PTT and audio.")
            else:
                QMessageBox.warning(self, "Find my radio",
                                    "Didn't recognise a radio. Is it switched on and plugged in by "
                                    "USB? Choose the devices by hand, or press Refresh and try again.")

    # ------------------------------------------------------------ CAT
    def start_cat(self, tune: bool = False):
        self.stop_cat()
        self.lb_cat.setVisible(self.cat_cfg.on)
        if not self.cat_cfg.on:
            return
        self._cat_show(None, "Connecting to the radio…")
        self.cat = CatPoller(self.cat_cfg)
        self.cat.freq.connect(self._cat_freq)
        self.cat.status.connect(self._cat_status)
        self.cat.tuned.connect(self._cat_tuned)
        if tune and self.cat_cfg.tune:
            mhz = parse_mhz(self._sstv_freq())
            if mhz:
                self.cat.tune(round(mhz * 1e6))           # sent as soon as the radio answers
        self.cat.start()

    def stop_cat(self):
        if self.cat is not None:
            self.cat.stop()
            self.cat.wait(3000)
            self.cat = None

    def set_cat(self, cfg: CatConfig):
        self.cat_cfg = cfg
        self.settings.setValue("cat/config", cfg.to_json())
        self.start_cat(tune=True)

    def cat_settings(self):
        if self._cat_finder is not None:
            return
        self.stop_cat()                           # free the port for Test / Search
        d = CatDialog(self, self.cat_cfg, list_serial_ports())
        if d.exec() == QDialog.DialogCode.Accepted:
            self.set_cat(d.config())
        else:
            self.start_cat()

    def _cat_show(self, ok: bool | None, msg: str):
        color = {True: "#090", False: "#c33", None: "#888"}[ok]
        self.lb_cat.setText(f"<span style='color:{color}'>●</span> CAT")
        self.lb_cat.setToolTip(("Following the radio: " if ok else "") + msg)

    def _cat_tuned(self, ok: bool, hz: int, msg: str):
        where = self._mhz_text(hz)
        if ok:
            self.statusBar().showMessage(f"Radio tuned to {where} MHz" + (f", {msg}" if msg else ""),
                                         8000)
        else:
            self.statusBar().showMessage(f"Couldn't tune the radio to {where} MHz: {msg}", 15000)

    def _cat_status(self, ok: bool, msg: str):
        self._cat_show(ok, msg)
        self.statusBar().showMessage(("CAT: " if ok else "CAT problem: ") + msg, 8000)

    @staticmethod
    def _mhz_text(hz: int) -> str:
        """14230000 -> '14.230', 7171500 -> '7.1715' (at least 3 decimals)."""
        text = f"{hz / 1e6:.6f}".rstrip("0")
        return text if len(text.split(".")[1]) >= 3 else f"{hz / 1e6:.3f}"

    def _cat_freq(self, hz: int):
        text = self._mhz_text(hz)
        self._cat_text = text
        if self.cb_freq.lineEdit().hasFocus():    # don't type over the user
            return
        if self.cb_freq.currentText() != text:
            self.cb_freq.setCurrentText(text)

    def _save_radio(self, *_):
        if getattr(self, "_loading", False):
            return
        s = self.settings
        s.setValue("radio/audio_in", self.cb_in.currentText())
        s.setValue("radio/audio_out", self.cb_out.currentText())
        s.setValue("radio/ptt", self.cb_ptt.currentText())
        s.setValue("radio/port", self.cb_port.currentData() or "")
        self.ptt.method = self.cb_ptt.currentText()
        self.ptt.port = self.cb_port.currentData() or None
        self.cb_port.setEnabled(self.ptt.needs_port)

    def _input_changed(self, *_):
        self._save_radio()
        if not getattr(self, "_loading", False):
            self.start_rx()

    # ------------------------------------------------------------ receive
    def start_rx(self):
        if self.rx is not None:
            self.rx.stop()
            self.rx.wait(2000)
            self.rx = None
        idx = self.cb_in.currentData()
        if idx is None:
            self.statusBar().showMessage("No audio input selected")
            return
        self.rx = RxWorker(idx)
        self.rx.waterfall_row.connect(self.waterfall.add_row)
        self.rx.level.connect(self.meter.set_level)
        self.rx.progress.connect(self._rx_progress)
        self.rx.finished_image.connect(self._rx_finished)
        self.rx.unsupported.connect(self._rx_unsupported)
        self.rx.abandoned.connect(self.clear_rx)
        self.rx.recent_audio.connect(self._rx_audio_ready)
        self.rx.error.connect(lambda m: self.statusBar().showMessage(m))
        self.rx.start()
        self.statusBar().showMessage(f"Listening on {self.cb_in.currentText()}", 5000)

    def _describe(self, r, started_by: str = "VIS") -> str:
        how = "" if started_by == "VIS" else "   (no header heard: started from sync)"
        return (f"{r.mode.name}   line {r.lines_received}/{r.mode.height}   "
                f"slant {r.slant_ppm:+.0f} ppm   tuning {r.freq_offset_hz:+.0f} Hz{how}")

    def _rx_progress(self, ev):
        self._rx_clear_timer.stop()
        r = ev.result
        self._show_rx(r.image)
        self.rx_status.setText("Receiving: " + self._describe(r, ev.started_by))

    def _rx_finished(self, ev):
        r = ev.result
        self._show_rx(r.image)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%SZ")
        base = history_dir() / f"{stamp}_{r.mode.name.replace(' ', '')}"
        self._remember_sstv_freq()
        try:
            r.image.save(base.with_suffix(".png"))
            wavfile.write(base.with_suffix(".wav"), ev.rate,
                          (np.clip(ev.audio, -1, 1) * 32767).astype(np.int16))
            self._add_history(base.with_suffix(".png"), front=True)
            saved = f"   saved {base.name}.png"
        except OSError as e:
            saved = f"   (couldn't save: {e})"
        self.rx_status.setText("Received: " + self._describe(r, ev.started_by) + saved)
        self._rx_clear_timer.start()          # it's in the history column; clear for the next

    def _rx_back_to_listening(self):
        """Clear the picture (it's saved and in the history) but keep the
        'Received: ...' status until the next picture starts."""
        self._show_rx(None)
        self.rx_view.setText("Listening for SSTV…")

    def _rx_unsupported(self, name: str):
        t = datetime.now(timezone.utc).strftime("%H:%M UTC")
        self.rx_status.setText(f"Heard {name} at {t}: SSTVMax can't decode that mode yet")

    def save_rx_audio(self):
        if self.rx is None:
            self.statusBar().showMessage("Not receiving: no audio to save", 5000)
            return
        self.rx.save_audio()

    def _rx_audio_ready(self, audio):
        if len(audio) == 0:
            self.statusBar().showMessage("No audio yet", 5000)
            return
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%SZ")
        path = history_dir() / f"{stamp}_audio.wav"
        try:
            history_dir().mkdir(parents=True, exist_ok=True)
            wavfile.write(path, RX_RATE, (np.clip(audio, -1, 1) * 32767).astype(np.int16))
        except OSError as e:
            self.statusBar().showMessage(f"Couldn't save audio: {e}", 8000)
            return
        self.statusBar().showMessage(f"Saved {len(audio) / RX_RATE:.0f} s of audio: {path}", 10000)

    def _show_folder(self):
        self.lb_folder.setText(str(history_dir()))

    def choose_pictures_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Save received pictures in", str(history_dir()))
        if not d:
            return
        self.settings.setValue("rx/folder", d)
        self._show_folder()
        self.history.clear()
        self._load_history()

    def clear_rx(self):
        self._show_rx(None)
        self.rx_view.setText("Listening for SSTV…")
        self.rx_status.setText("Listening")

    def _load_history(self):
        for p in sorted(history_dir().glob("*.png"), reverse=True)[:100]:
            self._add_history(p)

    def _add_history(self, path: Path, front: bool = False):
        try:
            pix = pil_to_qpixmap(Image.open(path))
        except OSError:
            return
        item = QListWidgetItem(QIcon(pix), path.stem[9:15])
        item.setData(Qt.ItemDataRole.UserRole, str(path))
        item.setToolTip(path.name)
        if front:
            self.history.insertItem(0, item)
        else:
            self.history.addItem(item)

    def _show_rx(self, img):
        self.rx_shown = img
        self._history_shown = None
        self.rx_view.set_image(img)

    def _history_clicked(self, item):
        self._rx_clear_timer.stop()
        path = item.data(Qt.ItemDataRole.UserRole)
        img = Image.open(path)
        img.load()                                   # read it now so the file isn't held open
        self._show_rx(img)
        self._history_shown = path
        self.rx_status.setText(f"Saved picture: {Path(path).name}")

    # ------------------------------------------------------------ transmit
    def choose_image(self):
        start = str(Path(self.settings.value("tx/last_image", "")).parent) if self.settings.value("tx/last_image") else ""
        path, _ = QFileDialog.getOpenFileName(self, "Choose a picture to send", start, IMAGE_FILTER)
        if path:
            self.load_tx_image(path)

    def load_tx_image(self, path: str):
        try:
            self.source_image = Image.open(path)
            self.source_image.load()
        except Exception as e:
            QMessageBox.warning(self, "Couldn't open picture", f"{path}\n\n{e}")
            return
        self.settings.setValue("tx/last_image", path)
        self._tx_options_changed()

    @property
    def tx_mode(self):
        return MODES[self.cb_mode.currentData()]

    def _tx_options_changed(self, *_):
        self.settings.setValue("tx/mode", self.cb_mode.currentData())
        self.settings.setValue("tx/fit", self.cb_fit.currentData())
        if self.source_image is None:
            return
        m = self.tx_mode
        self.fit_image = fit_to_frame(self.source_image, m.width, m.height, self.cb_fit.currentData())
        self._update_overlay()

    def _saved_level_db(self) -> float:
        db = self.settings.value("tx/level_db")
        if db is not None:
            return float(db)
        old = self.settings.value("tx/gain")            # v0.3.x and earlier: 1..100 %
        if old is not None:
            return max(LEVEL_MIN_DB, round(2 * 20 * np.log10(max(1, int(old)) / 100)) / 2)
        return -10.0

    def _gain_changed(self, v):
        db = v / 2
        self.lb_gain.setText(f"{db:.1f} dB")
        self.settings.setValue("tx/level_db", db)
        if getattr(self, "tx", None) is not None:
            self.tx.gain = self._gain()           # takes effect within ~0.1 s

    def _gain(self) -> float:
        return float(10 ** (self.sl_gain.value() / 2 / 20))

    def transmit(self):
        if self.tx_image is None:
            QMessageBox.information(self, "Transmit", "Choose a picture to send first.")
            return
        self._update_overlay()                     # refresh {UTC} etc. right before sending
        v = self._macro_values()
        if not self._check_station_id(" ".join(expand(e.text(), v) for e in
                                               (self.ed_top, self.ed_middle, self.ed_bottom))):
            return
        if not self._check_frequency():
            return
        m = self.tx_mode
        audio = encode(self.tx_image, m, AUDIO_RATE, gain=1.0)     # Level applied live
        vis_s = (sum(ms for _, ms in vis_tones(m.vis)) + m.preamble_ms) / 1000.0
        self._scan_timing = (vis_s, m.line_ms / 1000.0, m.height)
        self._start_tx(audio, f"Transmitting {m.name}")

    def tune(self):
        if not self._check_frequency():
            return
        self._scan_timing = None                   # no progress line for a tone
        audio = tune_signal(1.0)                                  # Level applied live
        self._start_tx(audio, "Tuning: stepping through the SSTV tones")

    def _start_tx(self, audio, what: str):
        if self.tx is not None:
            return
        if self.ptt.needs_port and not self.ptt.port:
            QMessageBox.warning(self, "PTT", "Choose a PTT port first (or set PTT to VOX or None).")
            return
        if self.rx is not None:
            self.rx.paused = True
        self._remember_sstv_freq()
        if self.cat is not None:
            self.cat.pause()                      # frees the port, in case PTT shares it
        self.tx = TxWorker(audio, self.cb_out.currentData(), self.ptt, gain=self._gain())
        self.tx.progress.connect(lambda f: self.tx_progress.setValue(int(f * 1000)))
        self.tx.done.connect(self._tx_done)
        self.tx.playing.connect(self._tx_playing)
        self._set_tx_ui(True)
        self.statusBar().showMessage(what + "…")
        self.tx.start()

    def _tx_playing(self, t0: float):
        self._play_start = t0
        if self._scan_timing is not None:
            self.tx_view.set_scan_line(0.0)
            self._scan_timer.start()

    def _update_scan_line(self):
        if self._play_start is None or self._scan_timing is None:
            return
        vis_s, line_s, height = self._scan_timing
        lines = (time.monotonic() - self._play_start - vis_s) / line_s
        self.tx_view.set_scan_line(lines / height)

    def _stop_scan_line(self):
        self._scan_timer.stop()
        self._scan_timing = None
        self._play_start = None
        self.tx_view.set_scan_line(None)

    def stop_tx(self):
        if self.tx is not None:
            self.tx.stop()

    def _tx_done(self, err: str):
        self.tx.wait(2000)
        self.tx = None
        self._stop_scan_line()
        self._set_tx_ui(False)
        self.tx_progress.setValue(0)
        if self.rx is not None:
            self.rx.paused = False
        if self.cat is not None:
            self.cat.resume()
        if err:
            self.statusBar().showMessage("Transmit stopped")
            QMessageBox.warning(self, "Transmit problem", err)
        else:
            self.statusBar().showMessage("Transmit finished", 5000)

    def _set_tx_ui(self, on: bool):
        self.b_tx.setEnabled(not on)
        self.b_tune.setEnabled(not on)
        self.b_stop.setEnabled(on)
        self.b_tx.setText("Transmitting…" if on else "Transmit")

    # ------------------------------------------------------------ window size
    def _restore_geometry(self):
        """Reopen where the user left it; first time, fit the screen we're on."""
        geo = self.settings.value("window/geometry")
        if geo is not None and self.restoreGeometry(geo):
            split = self.settings.value("window/vsplit")
            if split is not None:
                self.vsplit.restoreState(split)
            return
        screen = self.screen().availableGeometry()
        w = min(1240, int(screen.width() * 0.92))
        h = min(860, int(screen.height() * 0.90))
        self.resize(w, h)
        self.move(screen.x() + (screen.width() - w) // 2, screen.y() + (screen.height() - h) // 2)
        self.vsplit.setSizes([h - 200, 200])

    # ------------------------------------------------------------ shutdown
    def closeEvent(self, e):
        self.settings.setValue("window/geometry", self.saveGeometry())
        self.settings.setValue("window/vsplit", self.vsplit.saveState())
        if self.tx is not None:
            self.tx.stop()
            self.tx.wait(3000)
        self.ptt.unkey()                       # belt and braces
        if self.rx is not None:
            self.rx.stop()
            self.rx.wait(2000)
        self.stop_cat()
        if self._cat_finder is not None:
            self._cat_finder.cancel()
            self._cat_finder.wait(5000)
        for w in list(self._qrz_workers):       # let a logbook upload finish
            w.wait(11000)
        super().closeEvent(e)
