"""The SSTVMax main window."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from PIL import Image
from PySide6.QtCore import QSettings, QSize, QStandardPaths, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import (QComboBox, QFileDialog, QGridLayout, QGroupBox,
                               QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QMainWindow, QMessageBox, QProgressBar, QPushButton,
                               QSlider, QSplitter, QVBoxLayout, QWidget)
from scipy.io import wavfile

from .. import __version__
from ..dsp import MODES, encode
from ..imaging import fit_to_frame
from ..radio import (AUDIO_RATE, PTT_METHODS, Ptt, guess_ptt_port, guess_radio_audio,
                     list_audio_devices, list_serial_ports)
from .widgets import DropImageView, ImageView, LevelMeter, Waterfall, pil_to_qpixmap
from .workers import RxWorker, TxWorker

IMAGE_FILTER = "Images (*.png *.jpg *.jpeg *.webp *.bmp *.gif *.tif *.tiff)"
TUNE_SECONDS = 10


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
        self.tx_image: Image.Image | None = None

        central = QWidget()
        root = QVBoxLayout(central)
        root.addWidget(self._build_radio_box())

        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(self._build_rx_box())
        split.addWidget(self._build_tx_box())
        split.setSizes([1, 1])
        root.addWidget(split, 1)

        wf_row = QHBoxLayout()
        self.waterfall = Waterfall()
        self.meter = LevelMeter()
        self.meter.setToolTip("Receive audio level. Aim for green.")
        wf_row.addWidget(self.waterfall, 1)
        wf_row.addWidget(self.meter)
        root.addLayout(wf_row)
        self.setCentralWidget(central)
        self.resize(1200, 820)

        self.refresh_devices(first_time=True)
        self._load_history()
        last = self.settings.value("tx/last_image", "")
        if last and Path(last).exists():
            self.load_tx_image(last)
        self.start_rx()

    # ------------------------------------------------------------ layout
    def _build_radio_box(self) -> QGroupBox:
        box = QGroupBox("Radio")
        g = QGridLayout(box)
        self.cb_in, self.cb_out = QComboBox(), QComboBox()
        self.cb_ptt, self.cb_port = QComboBox(), QComboBox()
        self.cb_ptt.addItems(PTT_METHODS)
        for cb in (self.cb_in, self.cb_out, self.cb_port):
            cb.setMinimumWidth(220)
            cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        g.addWidget(QLabel("Audio in"), 0, 0)
        g.addWidget(self.cb_in, 0, 1)
        g.addWidget(QLabel("Audio out"), 0, 2)
        g.addWidget(self.cb_out, 0, 3)
        g.addWidget(QLabel("PTT"), 1, 0)
        g.addWidget(self.cb_ptt, 1, 1)
        g.addWidget(QLabel("PTT port"), 1, 2)
        g.addWidget(self.cb_port, 1, 3)
        b_refresh = QPushButton("Refresh")
        b_refresh.setToolTip("Look again for sound devices and serial ports")
        b_refresh.clicked.connect(lambda: self.refresh_devices())
        b_detect = QPushButton("Find my radio")
        b_detect.setToolTip("Pick the devices that look like a radio's USB connection")
        b_detect.clicked.connect(self.detect_radio)
        g.addWidget(b_refresh, 0, 4)
        g.addWidget(b_detect, 1, 4)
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
        v.addWidget(self.rx_view, 1)
        self.rx_status = QLabel("Listening")
        v.addWidget(self.rx_status)
        row = QHBoxLayout()
        b_clear = QPushButton("Clear")
        b_clear.setToolTip("Clear the receive picture (saved pictures are kept)")
        b_clear.clicked.connect(self.clear_rx)
        b_folder = QPushButton("Open folder")
        b_folder.setToolTip("Open the folder where received pictures are saved")
        b_folder.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(history_dir()))))
        b_change = QPushButton("Change…")
        b_change.setToolTip("Choose where received pictures are saved")
        b_change.clicked.connect(self.choose_pictures_folder)
        self.lb_folder = QLabel()
        self.lb_folder.setStyleSheet("color:#666;")
        self.lb_folder.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._show_folder()
        row.addWidget(b_clear)
        row.addSpacing(12)
        row.addWidget(QLabel("Saved to:"))
        row.addWidget(self.lb_folder, 1)
        row.addWidget(b_folder)
        row.addWidget(b_change)
        v.addLayout(row)
        self.history = QListWidget()
        self.history.setViewMode(QListWidget.ViewMode.IconMode)
        self.history.setFlow(QListWidget.Flow.LeftToRight)
        self.history.setWrapping(False)
        self.history.setIconSize(QSize(100, 80))
        self.history.setFixedHeight(118)
        self.history.setMovement(QListWidget.Movement.Static)
        self.history.itemClicked.connect(self._history_clicked)
        v.addWidget(self.history)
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

        row = QHBoxLayout()
        row.addWidget(QLabel("TX audio level"))
        self.sl_gain = QSlider(Qt.Orientation.Horizontal)
        self.sl_gain.setRange(1, 100)
        self.sl_gain.setValue(int(self.settings.value("tx/gain", 50)))
        self.sl_gain.setToolTip("Set this so the radio's ALC barely moves while sending “Tune”")
        self.lb_gain = QLabel()
        self.sl_gain.valueChanged.connect(self._gain_changed)
        self._gain_changed(self.sl_gain.value())
        row.addWidget(self.sl_gain, 1)
        row.addWidget(self.lb_gain)
        v.addLayout(row)

        row = QHBoxLayout()
        self.b_tune = QPushButton(f"Tune ({TUNE_SECONDS} s tone)")
        self.b_tune.setToolTip("Key the radio and send a steady tone, to set the TX audio level")
        self.b_tune.clicked.connect(self.tune)
        self.b_tx = QPushButton("Transmit")
        self.b_tx.setStyleSheet("font-weight:bold; padding:6px 18px;")
        self.b_tx.clicked.connect(self.transmit)
        self.b_stop = QPushButton("Stop")
        self.b_stop.setEnabled(False)
        self.b_stop.clicked.connect(self.stop_tx)
        row.addWidget(self.b_tune)
        row.addStretch(1)
        row.addWidget(self.b_tx)
        row.addWidget(self.b_stop)
        v.addLayout(row)
        self.tx_progress = QProgressBar()
        self.tx_progress.setRange(0, 1000)
        self.tx_progress.setTextVisible(False)
        self.tx_progress.setFixedHeight(8)
        v.addWidget(self.tx_progress)
        return box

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
        self._save_radio()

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
        self.rx.error.connect(lambda m: self.statusBar().showMessage(m))
        self.rx.start()
        self.statusBar().showMessage(f"Listening on {self.cb_in.currentText()}", 5000)

    def _describe(self, r) -> str:
        return (f"{r.mode.name}   line {r.lines_received}/{r.mode.height}   "
                f"slant {r.slant_ppm:+.0f} ppm   tuning {r.freq_offset_hz:+.0f} Hz")

    def _rx_progress(self, r):
        self.rx_view.set_image(r.image)
        self.rx_status.setText("Receiving: " + self._describe(r))

    def _rx_finished(self, ev):
        r = ev.result
        self.rx_view.set_image(r.image)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%SZ")
        base = history_dir() / f"{stamp}_{r.mode.name.replace(' ', '')}"
        try:
            r.image.save(base.with_suffix(".png"))
            wavfile.write(base.with_suffix(".wav"), ev.rate,
                          (np.clip(ev.audio, -1, 1) * 32767).astype(np.int16))
            self._add_history(base.with_suffix(".png"), front=True)
            saved = f"   saved {base.name}.png"
        except OSError as e:
            saved = f"   (couldn't save: {e})"
        self.rx_status.setText("Received: " + self._describe(r) + saved)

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
        self.rx_view.set_image(None)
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

    def _history_clicked(self, item):
        path = item.data(Qt.ItemDataRole.UserRole)
        self.rx_view.set_image(Image.open(path))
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
        self.tx_image = fit_to_frame(self.source_image, m.width, m.height, self.cb_fit.currentData())
        self.tx_view.set_image(self.tx_image)

    def _gain_changed(self, v):
        self.lb_gain.setText(f"{v}%")
        self.settings.setValue("tx/gain", v)

    def _gain(self) -> float:
        return self.sl_gain.value() / 100.0

    def transmit(self):
        if self.tx_image is None:
            QMessageBox.information(self, "Transmit", "Choose a picture to send first.")
            return
        audio = encode(self.tx_image, self.tx_mode, AUDIO_RATE, gain=self._gain())
        self._start_tx(audio, f"Transmitting {self.tx_mode.name}")

    def tune(self):
        t = np.arange(TUNE_SECONDS * AUDIO_RATE) / AUDIO_RATE
        audio = (self._gain() * np.sin(2 * np.pi * 1900 * t)).astype(np.float32)
        self._start_tx(audio, "Tuning: steady 1900 Hz tone")

    def _start_tx(self, audio, what: str):
        if self.tx is not None:
            return
        if self.ptt.needs_port and not self.ptt.port:
            QMessageBox.warning(self, "PTT", "Choose a PTT port first (or set PTT to VOX or None).")
            return
        if self.rx is not None:
            self.rx.paused = True
        self.tx = TxWorker(audio, self.cb_out.currentData(), self.ptt)
        self.tx.progress.connect(lambda f: self.tx_progress.setValue(int(f * 1000)))
        self.tx.done.connect(self._tx_done)
        self._set_tx_ui(True)
        self.statusBar().showMessage(what + "…")
        self.tx.start()

    def stop_tx(self):
        if self.tx is not None:
            self.tx.stop()

    def _tx_done(self, err: str):
        self.tx.wait(2000)
        self.tx = None
        self._set_tx_ui(False)
        self.tx_progress.setValue(0)
        if self.rx is not None:
            self.rx.paused = False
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

    # ------------------------------------------------------------ shutdown
    def closeEvent(self, e):
        if self.tx is not None:
            self.tx.stop()
            self.tx.wait(3000)
        self.ptt.unkey()                       # belt and braces
        if self.rx is not None:
            self.rx.stop()
            self.rx.wait(2000)
        super().closeEvent(e)
