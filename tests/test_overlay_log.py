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


def _inset_box(corner, w=320, h=256):
    """Region the inset covers (from overlay's sizing), for checking pixels."""
    margin, tw = max(4, w // 40), w // 3
    th = round(tw * 256 / 320)
    fw, fh = tw + 4 * max(1, w // 160), th + 4 * max(1, w // 160)
    x = margin if "left" in corner else w - margin - fw
    y = margin if "top" in corner else h - margin - fh
    return x, y, x + fw, y + fh


def test_inset_in_each_corner_and_text_beside_it():
    import numpy as np
    from sstvmax.overlay import INSET_CORNERS
    bg = Image.new("RGB", (320, 256), (40, 90, 160))
    ins = Image.new("RGB", (320, 256), (200, 40, 40))
    for corner in INSET_CORNERS:
        out = np.asarray(render(bg, "CQ CQ DE KC1VXV", "UR 595 FN42 TNX JOHN", ins, corner))
        x0, y0, x1, y1 = _inset_box(corner)
        inner = out[y0 + 4: y1 - 4, x0 + 4: x1 - 4]
        assert (inner == (200, 40, 40)).all(), corner            # inset intact: no text on it
        assert (out[y0 + 2, x0 + 2:x1 - 2] == 255).all()         # white border (inside 2 px of black)
        assert (out[y0, x0:x1] == 0).all()                       # black outline
        # the text on the inset's edge still got drawn (white pixels beside the inset)
        rows = slice(y0, y1)
        other = out[rows, x1 + 2:] if "left" in corner else out[rows, :x0 - 2]
        assert (other == 255).all(axis=2).any(), corner


def test_no_inset_unchanged():
    import numpy as np
    bg = Image.new("RGB", (320, 256), (40, 90, 160))
    a = np.asarray(render(bg, "CQ", "FN42"))
    b = np.asarray(render(bg, "CQ", "FN42", None, "top left"))
    assert (a == b).all()


def test_middle_line_is_drawn_in_the_middle():
    import numpy as np
    bg = Image.new("RGB", (320, 256), (40, 90, 160))
    out = np.asarray(render(bg, "", "", middle="KC1VXV"))
    white = np.where((out == 255).all(axis=2).any(axis=1))[0]
    assert len(white) and 90 < white.min() and white.max() < 166
    assert abs((white.min() + white.max()) / 2 - 128) < 8
    # empty middle changes nothing
    a = np.asarray(render(bg, "CQ", "FN42"))
    b = np.asarray(render(bg, "CQ", "FN42", middle=""))
    assert (a == b).all()


def test_middle_line_keeps_clear_of_a_tall_inset():
    import numpy as np
    bg = Image.new("RGB", (320, 256), (40, 90, 160))
    tall = Image.new("RGB", (100, 300), (200, 40, 40))       # inset reaches the middle
    for corner in ("bottom left", "top right"):
        out = np.asarray(render(bg, "", "", tall, corner, middle="KC1VXV DE KC1VXV"))
        red = (out == (200, 40, 40)).all(axis=2)
        ys, xs = np.where(red)
        inner = out[ys.min() + 2: ys.max() - 1, xs.min() + 2: xs.max() - 1]
        assert (inner == (200, 40, 40)).all(), corner           # no text on the inset
        assert (out[118:138] == 255).all(axis=2).any()          # middle text still drawn


def test_adif_tx_power():
    t = datetime(2026, 12, 26, 18, 0, tzinfo=timezone.utc)
    assert "<TX_PWR:2>50 " in adif_record(Qso("W1CALL", t, t, 14.23, "Martin 1", tx_pwr="50"))
    assert "TX_PWR" not in adif_record(Qso("W1CALL", t, t, 14.23, "Martin 1"))
