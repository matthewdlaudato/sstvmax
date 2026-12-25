from datetime import datetime, timezone

import numpy as np
from PIL import Image

from sstvmax.logbook import Qso, adif_record, append_qso, band_for, parse_mhz
from sstvmax.overlay import PRESETS, expand, render


def test_expand_macros():
    v = {"MY_CALL": "KC1VXV", "DX_CALL": "W1CALL", "RST_SENT": "595"}
    assert expand("{DX_CALL} DE {MY_CALL}", v) == "W1CALL DE KC1VXV"
    assert expand("UR {RST_SENT} {MY_GRID}", v) == "UR 595"        # empty macro, tidy spaces
    assert expand("{NOPE} hi", v) == "hi"


def test_presets_use_known_macros():
    for top, bottom in PRESETS.values():
        assert "{" in top or "{" in bottom


def test_render_draws_text_inside_frame():
    img = Image.new("RGB", (320, 256), (40, 90, 160))
    out = render(img, "W1CALL DE KC1VXV", "UR 595 FN42")
    diff = np.abs(np.asarray(out, int) - np.asarray(img, int)).sum(axis=2) > 0
    rows = np.flatnonzero(diff.any(axis=1))
    assert rows.min() < 60 and rows.max() > 200          # one line near top, one near bottom
    assert out.size == img.size
    assert np.asarray(img).max() == 160                  # original untouched


def test_render_shrinks_long_text_to_fit():
    img = Image.new("RGB", (320, 256))
    out = render(img, "THIS IS A VERY LONG LINE OF TEXT FOR A SMALL PICTURE", "")
    cols = np.flatnonzero((np.asarray(out).sum(axis=2) > 0).any(axis=0))
    assert cols.min() > 0 and cols.max() < 319


def test_band_and_freq():
    assert band_for(14.230) == "20m" and band_for(7.171) == "40m" and band_for(3.845) == "80m"
    assert band_for(28.680) == "10m" and band_for(99.0) == "" and band_for(None) == ""
    assert parse_mhz("14.230") == 14.23 and parse_mhz("14230") == 14.23
    assert parse_mhz("14.230 MHz") == 14.23 and parse_mhz("abc") is None


def test_adif_record():
    t = datetime(2026, 12, 25, 18, 5, 9, tzinfo=timezone.utc)
    q = Qso("W1CALL", t, t, 14.23, "Martin 1", "595", "575", "KC1VXV", "FN42")
    r = adif_record(q)
    for f in ["<CALL:4>W1CALL", "<QSO_DATE:8>20261225", "<TIME_ON:6>180509", "<BAND:3>20m",
              "<FREQ:5>14.23", "<MODE:4>SSTV", "<RST_SENT:3>595", "<RST_RCVD:3>575",
              "<STATION_CALLSIGN:6>KC1VXV", "<MY_GRIDSQUARE:4>FN42", "<COMMENT:8>Martin 1"]:
        assert f in r
    assert r.endswith("<EOR>\n")


def test_append_writes_header_once(tmp_path):
    p = tmp_path / "sub" / "log.adi"
    t = datetime.now(timezone.utc)
    append_qso(p, Qso("W1CALL", t, t, 14.23, "Scottie 1"))
    append_qso(p, Qso("K1CALL", t, t, 7.171, "Martin 1"))
    text = p.read_text()
    assert text.count("<EOH>") == 1 and text.count("<EOR>") == 2
    assert text.index("<EOH>") < text.index("W1CALL") < text.index("K1CALL")
