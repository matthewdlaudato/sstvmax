"""Starting a picture from its sync pulses when the VIS header was missed."""

import numpy as np
import pytest

from impair import add_noise, clock_drift, make_test_pattern, mean_abs_error, mistune, pad
from sstvmax.dsp import MODES, encode
from sstvmax.dsp.live import RX_RATE, Finished, LiveReceiver, Progress

R = RX_RATE


def run(audio, chunk=1200, step_every=10):
    rx = LiveReceiver()
    events = []
    for i, a in enumerate(range(0, len(audio), chunk)):
        rx.feed(audio[a:a + chunk])
        if i % step_every == step_every - 1:
            events += rx.step()
    return events


def rows_error(a, b, rows):
    a = np.asarray(a, float)[rows]
    b = np.asarray(b, float)[rows]
    return float(np.mean(np.abs(a - b)))


@pytest.fixture(scope="module")
def pattern():
    return make_test_pattern()


@pytest.mark.parametrize("key", ["martin1", "martin2", "scottie1", "scottie2", "robot36"])
def test_picture_without_header(pattern, key):
    """No VIS at all: the picture starts from its syncs, and the top is recovered
    once the picture ends (it is always mode.height lines long)."""
    m = MODES[key]
    if (m.width, m.height) != pattern.size:
        pattern = make_test_pattern(m.width, m.height)
    x = encode(pattern, m, R, with_vis=False)
    x = mistune(clock_drift(x, 300), 40, R)
    x = add_noise(pad(x, R, 3, 14), 12, R)
    done = [e for e in run(x) if isinstance(e, Finished)]
    assert len(done) == 1
    e = done[0]
    assert e.started_by == "sync"
    assert e.result.mode is MODES[key]
    assert abs(e.result.freq_offset_hz - 40) < 15
    assert mean_abs_error(pattern, e.result.image) < (45 if key == "robot36" else 30)


@pytest.mark.parametrize("lines", [37, 38])
def test_robot36_joined_on_odd_or_even_line(lines):
    """Joined a Robot 36 partway: whichever line it starts on, the R-Y and B-Y
    lines are paired correctly (wrong pairing turns colours purple/green)."""
    m = MODES["robot36"]
    pat = make_test_pattern(m.width, m.height)
    x = encode(pat, m, R, with_vis=False)
    cut = int((lines * m.line_ms + 40) * R / 1000)
    x = add_noise(pad(x[cut:], R, 2, 40), 15, R)
    done = [e for e in run(x) if isinstance(e, Finished)]
    assert len(done) == 1
    box = (0, lines + 10, 320, 240)
    assert mean_abs_error(pat.crop(box), done[0].result.image.crop(box)) < 30


def test_joined_partway(pattern):
    """Tuned in after line 100: the lines received land in the right rows."""
    m = MODES["scottie1"]
    x = encode(pattern, m, R, with_vis=False)
    cut = int((m.preamble_ms + 100 * m.line_ms) * R / 1000)
    x = add_noise(pad(x[cut:], R, 2, 40), 15, R)
    done = [e for e in run(x) if isinstance(e, Finished)]
    assert len(done) == 1
    assert mean_abs_error(pattern.crop((0, 110, 320, 256)), done[0].result.image.crop((0, 110, 320, 256))) < 25


def test_header_still_preferred(pattern):
    x = add_noise(pad(encode(pattern, MODES["martin1"], R), R, 2, 3), 15, R)
    done = [e for e in run(x) if isinstance(e, Finished)]
    assert [e.started_by for e in done] == ["VIS"]


def test_no_false_start_in_noise():
    rng = np.random.default_rng(5)
    x = rng.normal(0, 0.1, R * 120)
    assert run(x) == []


def test_no_false_start_on_steady_tone():
    """An interfering carrier near 1200 Hz reads like sync at every position."""
    t = np.arange(R * 60) / R
    x = add_noise(0.5 * np.sin(2 * np.pi * 1210 * t), 10, R)
    assert run(x) == []


def test_picture_that_stops_early_is_finished(pattern):
    """The sender stops halfway (VIS heard): finish when the syncs stop, and
    leave the unsent lines black."""
    m = MODES["martin1"]
    x = encode(pattern, m, R)
    half = int((910 + 128 * m.line_ms) * R / 1000)
    x = add_noise(pad(x[:half], R, 2, 40), 15, R)
    done = [e for e in run(x) if isinstance(e, Finished)]
    assert len(done) == 1
    r = done[0].result
    assert 120 <= r.lines_received <= 130
    assert np.asarray(r.image)[140:].max() == 0


def _fade(x, start_s, length_s, rate, seed=3):
    """Replace a stretch of the signal with noise at the same level (a deep fade)."""
    x = x.copy()
    a, b = int(start_s * rate), int((start_s + length_s) * rate)
    x[a:b] = np.random.default_rng(seed).normal(0, np.std(x), b - a) * 0.3
    return x


def test_deep_fade_does_not_split_the_picture(pattern):
    """A 15 s fade in the middle: one picture, not two halves."""
    m = MODES["martin1"]
    x = add_noise(pad(encode(pattern, m, R), R, 2, 3), 15, R)
    x = _fade(x, 2 + 0.91 + 100 * m.line_ms / 1000, 15, R)
    events = run(x)
    done = [e for e in events if isinstance(e, Finished)]
    assert len(done) == 1
    r = done[0].result
    assert r.lines_received == m.height
    rows = list(range(0, 95)) + list(range(140, 256))           # outside the fade
    assert rows_error(pattern, r.image, rows) < 25


def test_weak_picture_is_not_cut_short(pattern):
    """Noisy enough that sync readings wander: still one full picture."""
    m = MODES["scottie1"]
    x = add_noise(pad(encode(pattern, m, R), R, 2, 3), 3, R)
    done = [e for e in run(x) if isinstance(e, Finished)]
    assert len(done) == 1
    assert done[0].result.lines_received == m.height


def test_cut_off_then_quick_reply(pattern):
    """A picture stops halfway and the reply starts 3 s later: the first is
    finished (cut short) as the reply's header arrives, and the reply decodes."""
    m1, m2 = MODES["martin1"], MODES["scottie2"]
    a = encode(pattern, m1, R)
    a = a[: int((910 + 120 * m1.line_ms) * R / 1000)]
    x = np.concatenate([pad(a, R, 2, 3), pad(encode(pattern, m2, R), R, 0, 3)])
    x = add_noise(x, 15, R)
    done = [e for e in run(x) if isinstance(e, Finished)]
    assert [e.result.mode.name for e in done] == ["Martin 1", "Scottie 2"]
    assert 112 <= done[0].result.lines_received <= 125
    assert done[1].result.lines_received == m2.height
    assert mean_abs_error(pattern, done[1].result.image) < 25


def test_second_headerless_picture_after_a_joined_one(pattern):
    """What happened on the air: joined a picture partway (no header), and the
    next one's header was lost too. The first must not hold on, and the second
    must be caught from its start."""
    m = MODES["martin1"]
    first = encode(pattern, m, R, with_vis=False)
    first = first[int(150 * m.line_ms * R / 1000):]           # tuned in at line 150
    second = encode(pattern, m, R, with_vis=False)
    x = np.concatenate([pad(first, R, 2, 4), pad(second, R, 0, 40)])
    x = add_noise(x, 12, R)
    done = [e for e in run(x) if isinstance(e, Finished)]
    assert len(done) == 2
    assert done[1].result.lines_received == m.height
    assert mean_abs_error(pattern, done[1].result.image) < 30
