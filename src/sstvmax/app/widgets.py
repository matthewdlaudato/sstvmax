"""Small display widgets: images, the waterfall, and the input level meter."""

from __future__ import annotations

import numpy as np
from PIL import Image
from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QLabel, QSizePolicy, QWidget

from .workers import WATERFALL_MAX_HZ


def pil_to_qpixmap(img: Image.Image) -> QPixmap:
    rgb = img.convert("RGB")
    data = rgb.tobytes()
    qimg = QImage(data, rgb.width, rgb.height, 3 * rgb.width, QImage.Format.Format_RGB888)
    return QPixmap.fromImage(qimg.copy())


class ImageView(QLabel):
    """Shows an image scaled to fit, keeping its aspect ratio."""

    def __init__(self, placeholder: str = ""):
        super().__init__()
        self._pix: QPixmap | None = None
        self._scan: float | None = None       # 0..1 down the picture, or None
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(160, 120)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.setStyleSheet("background:#111; color:#888; border:1px solid #333;")
        self.setText(placeholder)

    def set_image(self, img: Image.Image | None):
        self._pix = pil_to_qpixmap(img) if img is not None else None
        self._rescale()

    def set_scan_line(self, frac: float | None):
        """Show a moving line (transmit progress); the part below it is dimmed."""
        self._scan = None if frac is None else min(1.0, max(0.0, frac))
        self.update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._rescale()

    def paintEvent(self, e):
        super().paintEvent(e)
        pm = self.pixmap()
        if self._scan is None or pm is None or pm.isNull():
            return
        # where the scaled picture sits inside the label (centred)
        w, h = pm.width() / pm.devicePixelRatio(), pm.height() / pm.devicePixelRatio()
        x0 = (self.width() - w) / 2
        y0 = (self.height() - h) / 2
        y = y0 + h * self._scan
        p = QPainter(self)
        p.fillRect(QRectF(x0, y, w, y0 + h - y), QColor(0, 0, 0, 110))
        p.setPen(QPen(QColor(255, 60, 60), 2))
        p.drawLine(int(x0), int(y), int(x0 + w), int(y))
        p.end()

    def _rescale(self):
        if self._pix is None:
            self.setPixmap(QPixmap())
            return
        self.setPixmap(self._pix.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation))


class DropImageView(ImageView):
    """An ImageView you can drop a picture file onto."""

    file_dropped = Signal(str)

    def __init__(self, placeholder: str):
        super().__init__(placeholder)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        urls = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if urls:
            self.file_dropped.emit(urls[0])


def _palette() -> np.ndarray:
    """256-entry black -> blue -> cyan -> yellow -> white colour map."""
    stops = np.array([[0, 0, 0], [0, 0, 140], [0, 170, 220], [255, 230, 0], [255, 255, 255]], float)
    x = np.linspace(0, len(stops) - 1, 256)
    i = np.minimum(x.astype(int), len(stops) - 2)
    f = (x - i)[:, None]
    return (stops[i] * (1 - f) + stops[i + 1] * f).astype(np.uint8)


class Waterfall(QWidget):
    """Scrolling spectrum, 0..3000 Hz, with the SSTV tone frequencies marked."""

    MARKS = [(1200, "sync"), (1500, "black"), (1900, "VIS"), (2300, "white")]

    def __init__(self, rows: int = 140):
        super().__init__()
        self.setMinimumHeight(60)
        self._rows = rows
        self._img: np.ndarray | None = None
        self._lut = _palette()
        self._floor = None

    def add_row(self, db: np.ndarray):
        n = len(db)
        if self._img is None or self._img.shape[1] != n:
            self._img = np.zeros((self._rows, n, 3), np.uint8)
        # auto-level: track the noise floor so the display adapts to any input level
        floor = float(np.percentile(db, 30))
        self._floor = floor if self._floor is None else 0.95 * self._floor + 0.05 * floor
        v = np.clip((db - self._floor + 5) / 40.0, 0, 1)
        self._img = np.roll(self._img, 1, axis=0)
        self._img[0] = self._lut[(v * 255).astype(np.uint8)]
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, QColor("#000"))
        top = 16
        if self._img is not None:
            img = np.ascontiguousarray(self._img)
            q = QImage(img.data, img.shape[1], img.shape[0], 3 * img.shape[1],
                       QImage.Format.Format_RGB888)
            p.drawImage(QRectF(0, top, w, h - top), q)
        p.setFont(QFont("", 8))
        for hz, label in self.MARKS:
            x = int(w * hz / WATERFALL_MAX_HZ)
            p.setPen(QPen(QColor(255, 80, 80, 160), 1, Qt.PenStyle.DashLine))
            p.drawLine(x, top, x, h)
            p.setPen(QColor("#ccc"))
            p.drawText(x + 3, 12, f"{hz}" if w < 1100 else f"{hz} {label}")
        p.end()


class LevelMeter(QWidget):
    """Receive level in dBFS.

    SSTV is FM: the picture is in the tone's frequency, not its loudness, so a
    wide range of levels decodes equally well. Only the extremes matter:
    near 0 dBFS the sound card clips; far down, its own noise takes over.
    """

    LOW_DB = -60.0       # below this: too quiet (yellow)
    HIGH_DB = -10.0      # above this: close to clipping (red)

    def __init__(self):
        super().__init__()
        self.setFixedWidth(48)
        self._db = -90.0
        self.setToolTip("Receive audio level (dBFS). Anywhere in the green decodes fine; "
                        "red means turn the radio's USB audio level down.")

    def set_level(self, db: float):
        self._db = 0.7 * self._db + 0.3 * db if db > self._db else 0.9 * self._db + 0.1 * db
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, QColor("#111"))
        top = 16
        bar_h = h - top
        frac = min(1.0, max(0.0, (self._db + 80) / 80))      # -80..0 dBFS
        if self._db > self.HIGH_DB:
            col = QColor("#e33")
        elif self._db < self.LOW_DB:
            col = QColor("#cc3")
        else:
            col = QColor("#3c3")
        p.fillRect(4, top + int(bar_h * (1 - frac)), w - 8, int(bar_h * frac), col)
        p.setPen(QColor("#ccc"))
        p.setFont(QFont("", 8))
        p.drawText(0, 0, w, top, Qt.AlignmentFlag.AlignCenter, f"{self._db:.0f}")
        p.end()


class ElidedLabel(QLabel):
    """A one-line label that shortens long text with … instead of forcing the
    window wider. The full text is in the tooltip."""

    def __init__(self, text: str = "", mode=Qt.TextElideMode.ElideMiddle):
        super().__init__()
        self._full = ""
        self._mode = mode
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(40)
        self.setText(text)

    def setText(self, text: str):
        self._full = text
        self.setToolTip(text)
        self._elide()

    def text(self) -> str:
        return self._full

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._elide()

    def _elide(self):
        super().setText(self.fontMetrics().elidedText(self._full, self._mode, max(10, self.width())))
