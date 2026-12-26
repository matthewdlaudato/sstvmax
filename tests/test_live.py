"""The live receiver, fed audio in sound-card-sized chunks."""

import numpy as np
import pytest

from impair import add_noise, clock_drift, make_test_pattern, mean_abs_error, pad
from sstvmax.dsp import MODES, encode
from sstvmax.dsp.live import IDLE_KEEP_S, Finished, LiveReceiver, Progress, StreamDecimator

IN_RATE = 48000


def run(audio_48k, chunk=4800, step_every=10):
    """Feed audio like the sound card would; return all events."""
    dec = StreamDecimator(IN_RATE)
    rx = LiveReceiver()
    events = []
    for i, a in enumerate(range(0, len(audio_48k), chunk)):
        rx.feed(dec.process(audio_48k[a:a + chunk]))
        if i % step_every == 0:
            events += rx.step()
    events += rx.step()
    return events, rx


@pytest.fixture(scope="module")
def pattern():
    return make_test_pattern()


def test_decimator_has_no_seams():
    t = np.arange(48000 * 2) / 48000
    x = np.sin(2 * np.pi * 1000 * t)
    d1 = StreamDecimator(48000).process(x)
    dec = StreamDecimator(48000)
    d2 = np.concatenate([dec.process(x[a:a + 1234]) for a in range(0, len(x), 1234)])
    assert len(d1) == len(d2) == len(x) // 4
    assert np.allclose(d1, d2)


def test_two_images_back_to_back(pattern):
    m1 = encode(pattern, MODES["scottie1"], IN_RATE)
    m2 = encode(pattern, MODES["martin1"], IN_RATE)
    audio = np.concatenate([pad(m1, IN_RATE, 2, 1), pad(m2, IN_RATE, 1, 3)])
    audio = add_noise(clock_drift(audio, 300), 12, IN_RATE)
    events, rx = run(audio)
    done = [e for e in events if isinstance(e, Finished)]
    assert [e.result.mode.name for e in done] == ["Scottie 1", "Martin 1"]
    for e in done:
        assert mean_abs_error(pattern, e.result.image) < 25
        assert e.result.slant_ppm == pytest.approx(300, abs=30)
        assert len(e.audio) / e.rate > e.result.mode.image_ms / 1000   # recording kept
    assert any(isinstance(e, Progress) for e in events)
    assert not rx.receiving
    assert len(rx.buf) <= (IDLE_KEEP_S + 1) * rx.rate   # memory trimmed while idle


def test_reset_abandons_image(pattern):
    audio = pad(encode(pattern, MODES["martin1"], IN_RATE), IN_RATE)[: IN_RATE * 20]
    dec, rx = StreamDecimator(IN_RATE), LiveReceiver()
    for a in range(0, len(audio), IN_RATE):            # one second at a time
        rx.feed(dec.process(audio[a:a + IN_RATE]))
        rx.step()
    assert rx.receiving
    rx.reset()
    assert not rx.receiving


def test_unsupported_mode_is_reported(pattern):
    from dataclasses import replace
    from sstvmax.dsp.live import Unsupported
    fake_pd120 = replace(MODES["martin1"], vis=95)     # a VIS we can't decode yet
    audio = pad(encode(pattern, fake_pd120, IN_RATE)[: IN_RATE * 3], IN_RATE, 1, 2)
    events, _ = run(audio)
    heard = [e for e in events if isinstance(e, Unsupported)]
    assert [e.name for e in heard] == ["PD120"]
    assert not any(isinstance(e, (Progress, Finished)) for e in events)
