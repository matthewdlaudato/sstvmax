"""Round-trip tests: encode a test pattern, impair the audio like a radio path
would, decode it, and check the image and the measurements."""

import numpy as np
import pytest

from impair import (add_noise, clock_drift, mean_abs_error, mistune, pad,
                    make_test_pattern)
from sstvmax.dsp import MODES, decode, encode
from sstvmax.dsp.decoder import demodulate, find_vis
from sstvmax.dsp.encoder import vis_tones

RATE = 48000
MODE_KEYS = ["martin1", "martin2", "scottie1", "scottie2", "robot36"]
# Robot 36 sends colour at half resolution (one chroma line per line pair) and
# its pixels are short, so it never matches the pattern as closely
CLEAN_TOL = {"robot36": 6.0}
NOISY_TOL = {"robot36": 45.0}


class Patterns(dict):
    """mode key -> test pattern at that mode's size."""

    def __missing__(self, key):
        m = MODES[key]
        self[key] = make_test_pattern(m.width, m.height)
        return self[key]


@pytest.fixture(scope="module")
def pattern():
    return Patterns()


@pytest.fixture(scope="module")
def audio(pattern):
    return {k: encode(pattern[k], MODES[k], RATE) for k in MODE_KEYS}


def test_mode_timing():
    assert MODES["martin1"].line_ms == pytest.approx(446.446, abs=1e-3)
    assert MODES["scottie1"].line_ms == pytest.approx(428.22, abs=1e-3)
    assert MODES["martin2"].line_ms == pytest.approx(226.798, abs=1e-3)
    assert MODES["scottie2"].line_ms == pytest.approx(277.692, abs=1e-3)
    assert MODES["robot36"].line_ms == pytest.approx(150.0, abs=1e-3)
    assert MODES["robot36"].image_ms == pytest.approx(36000.0, abs=1e-3)


@pytest.mark.parametrize("key", MODE_KEYS)
def test_transmission_length(audio, key):
    m = MODES[key]
    vis_ms = sum(ms for _, ms in vis_tones(m.vis))
    assert len(audio[key]) == round((vis_ms + m.image_ms) * RATE / 1000)


def test_vis_parity():
    # Martin 1 = 44 = 0101100 (3 ones -> parity 1); Scottie 1 = 60 (4 ones -> 0)
    assert vis_tones(44)[11][0] == 1100.0
    assert vis_tones(60)[11][0] == 1300.0


def test_gain(pattern):
    x = encode(pattern["martin1"], MODES["martin1"], RATE, gain=0.25)
    assert np.max(np.abs(x)) == pytest.approx(0.25, rel=1e-3)


def test_wrong_size_rejected():
    with pytest.raises(ValueError):
        encode(np.zeros((100, 100, 3), np.uint8), MODES["martin1"], RATE)


@pytest.mark.parametrize("key", MODE_KEYS)
def test_clean_round_trip(pattern, audio, key):
    r = decode(pad(audio[key], RATE), RATE)
    assert r is not None and r.mode is MODES[key]
    assert mean_abs_error(pattern[key], r.image) < CLEAN_TOL.get(key, 2.0)
    assert abs(r.slant_ppm) < 10
    assert r.lines_synced >= MODES[key].height - 6


@pytest.mark.parametrize("key", MODE_KEYS)
@pytest.mark.parametrize("ppm", [-800, 300])
def test_slant_correction(pattern, audio, key, ppm):
    r = decode(pad(clock_drift(audio[key], ppm), RATE), RATE)
    assert r is not None
    assert r.slant_ppm == pytest.approx(ppm, abs=10)
    assert mean_abs_error(pattern[key], r.image) < CLEAN_TOL.get(key, 2.0)


@pytest.mark.parametrize("key", MODE_KEYS)
def test_mistuning(pattern, audio, key):
    r = decode(pad(mistune(audio[key], 60, RATE), RATE), RATE)
    assert r is not None
    assert r.freq_offset_hz == pytest.approx(60, abs=3)
    assert mean_abs_error(pattern[key], r.image) < CLEAN_TOL.get(key, 2.0)


@pytest.mark.parametrize("key", MODE_KEYS)
def test_combined_impairments(pattern, audio, key):
    y = add_noise(pad(mistune(clock_drift(audio[key], 500), -40, RATE), RATE), 8, RATE)
    r = decode(y, RATE)
    assert r is not None and r.mode is MODES[key]
    assert r.slant_ppm == pytest.approx(500, abs=20)
    assert r.freq_offset_hz == pytest.approx(-40, abs=5)
    assert mean_abs_error(pattern[key], r.image) < NOISY_TOL.get(key, 30)


@pytest.mark.parametrize("key", MODE_KEYS)
def test_weak_signal_still_found(audio, key):
    """At 0 dB SNR the picture is noisy, but the mode and geometry must be right."""
    r = decode(add_noise(pad(audio[key], RATE), 0, RATE), RATE)
    assert r is not None and r.mode is MODES[key]
    assert abs(r.slant_ppm) < 50


def test_no_false_vis_in_noise():
    y = np.random.default_rng(5).normal(0, 0.3, RATE * 60)
    assert find_vis(demodulate(y, RATE)) is None


def test_finds_second_transmission(pattern, audio):
    """Two images back to back: searching after the first finds the second."""
    y = np.concatenate([pad(audio["martin1"], RATE), pad(audio["scottie1"], RATE)])
    first = decode(y, RATE)
    second = decode(y, RATE, search_from=first.end_sample)
    assert first.mode is MODES["martin1"]
    assert second is not None and second.mode is MODES["scottie1"]
    assert mean_abs_error(pattern["scottie1"], second.image) < 2.0


def test_robot36_colours(pattern, audio):
    """Colour bars come out the right colour (R-Y and B-Y lines not swapped)."""
    r = decode(pad(audio["robot36"], RATE), RATE)
    img = np.asarray(r.image, float)
    for i, want in enumerate([(255, 255, 0), (0, 255, 255), (255, 0, 255), (255, 0, 0)]):
        x = int((i + 1 if i < 2 else i + 2) * 40 + 20)          # yellow, cyan, magenta, red
        got = img[20:60, x - 5:x + 5].reshape(-1, 3).mean(axis=0)
        assert np.abs(got - want).max() < 30, (want, got)


def test_robot36_one_line_out_still_pairs_colour_right(pattern):
    """A picture anchored a line early (as a sync start can be): the separator
    tones put R-Y and B-Y back in the right pairs."""
    from sstvmax.dsp.decoder import decode_from
    m, rate = MODES["robot36"], 12000
    track = demodulate(pad(encode(pattern["robot36"], m, rate, with_vis=False), rate, 1, 2), rate)
    r = decode_from(track, m, rate - int(m.line_ms * rate / 1000))
    want = pattern["robot36"].crop((0, 1, 320, 239))
    assert mean_abs_error(want, r.image.crop((0, 2, 320, 240))) < 6
