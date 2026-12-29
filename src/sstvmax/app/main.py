"""Start the SSTVMax desktop app."""

import sys


def self_test() -> int:
    """Used by CI on the packaged app: load every part, decode an image, open
    the window offscreen, and exit 0 only if all of it worked."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import numpy as np
    import serial.tools.list_ports  # noqa: F401
    import sounddevice as sd
    from PySide6.QtWidgets import QApplication

    from ..dsp import MODES, decode, encode
    from .main_window import MainWindow

    sd.query_devices()                                   # PortAudio library loads
    m = MODES["martin1"]
    img = np.zeros((m.height, m.width, 3), np.uint8)
    img[:, :, 0] = np.arange(m.width) * 255 // m.width
    x = np.concatenate([np.zeros(12000), encode(img, m, 12000), np.zeros(12000)])
    r = decode(x, 12000)
    assert r is not None and r.mode is m, "decode failed"
    import ssl  # noqa: F401  (HTTPS for QRZ.com is bundled)

    from ..credentials import forget, protect, unprotect
    from ..qrz import parse_callsign, parse_logbook_reply
    stored = protect("self-test pw", "self-test")         # DPAPI / Keychain
    assert unprotect(stored) == "self-test pw", "password storage failed"
    forget(stored)
    assert parse_callsign("<QRZDatabase><Callsign><call>N0CALL</call><fname>A</fname>"
                          "</Callsign></QRZDatabase>").name == "A", "QRZ parse failed"
    assert parse_logbook_reply("RESULT=OK&COUNT=1")["RESULT"] == "OK", "QRZ logbook parse failed"
    app = QApplication(sys.argv)
    app.setApplicationName("SSTVMax-selftest")
    app.setOrganizationName("SSTVMax")
    w = MainWindow()
    w.show()
    app.processEvents()
    from .settings import SettingsDialog
    from ..cat import CatConfig, parse_civ_freq, parse_text_freq
    d = SettingsDialog(w, CatConfig())
    for i in range(d.tabs.count()):
        d.tabs.setCurrentIndex(i)
        app.processEvents()
    d.close()
    assert parse_text_freq(b"FA014230000;") == 14230000, "CAT text parse failed"
    assert parse_civ_freq(bytes.fromhex("FEFEE094030000231400FD")) == (0x94, 14230000), "CI-V parse failed"
    import serial  # noqa: F401  (pyserial is bundled)
    w.close()
    return 0


def main() -> int:
    if "--self-test" in sys.argv:
        try:
            return self_test()
        except Exception:
            import traceback
            traceback.print_exc()
            return 1

    from PySide6.QtWidgets import QApplication

    from .. import __version__
    from .main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("SSTVMax")
    app.setOrganizationName("SSTVMax")
    app.setApplicationVersion(__version__)
    w = MainWindow()
    w.show()
    from PySide6.QtCore import QTimer
    QTimer.singleShot(0, w.first_run_check)      # asks for call/grid/license once
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
