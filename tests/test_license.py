import pytest

from sstvmax.license import can_transmit, listen_only, sideband, signal_span


@pytest.mark.parametrize("f", [14.230, 14.233, 21.340, 28.680, 3.845, 7.180, 7.178, 7.300, 4.000])
def test_general_allowed(f):
    assert can_transmit(f, "General")[0]


@pytest.mark.parametrize("f", [7.171, 7.173, 7.175, 3.730, 3.801, 14.200, 21.250])
def test_general_not_allowed(f):
    ok, why = can_transmit(f, "General")
    assert not ok and why


def test_extra_can_use_7171():
    assert can_transmit(7.171, "Extra")[0]
    assert can_transmit(7.171, "Advanced")[0]


def test_band_edge_counts_the_whole_signal():
    # LSB dial 7.1765: signal 7.1742-7.1754 straddles the 7.175 General edge
    ok, why = can_transmit(7.1765, "General")
    assert not ok and "edge" in why and "LSB" in why
    # USB dial 14.2245: signal 14.2256-14.2268, inside General from 14.225
    assert can_transmit(14.2245, "General")[0]
    ok, why = can_transmit(14.2235, "General")          # 14.2246-14.2258 straddles 14.225
    assert not ok and "USB" in why


@pytest.mark.parametrize("f,sb", [(1.890, "LSB"), (3.845, "LSB"), (7.171, "LSB"), (5.357, "USB"),
                                  (14.230, "USB"), (21.340, "USB"), (28.680, "USB"),
                                  (145.500, "USB"), (None, "USB")])
def test_sideband_follows_the_band(f, sb):
    assert sideband(f) == sb


def test_signal_span():
    lo, hi = signal_span(7.171)
    assert lo == pytest.approx(7.1687) and hi == pytest.approx(7.1699)
    lo, hi = signal_span(14.230)
    assert lo == pytest.approx(14.2311) and hi == pytest.approx(14.2323)


def test_top_edge():
    assert can_transmit(14.347, "General")[0]           # signal ends 14.3493
    assert not can_transmit(14.349, "General")[0]       # signal ends 14.3513, past 14.350


def test_technician():
    assert can_transmit(28.400, "Technician")[0]
    assert not can_transmit(14.230, "Technician")[0]
    assert can_transmit(145.500, "Technician")[0]


def test_not_us_never_warns():
    assert can_transmit(7.171, "Not US")[0]
    assert can_transmit(None, "Not US")[0]


def test_unknown_frequency_warns():
    assert not can_transmit(None, "General")[0]


def test_outside_any_segment():
    ok, why = can_transmit(10.130, "Extra")                # 30 m: no phone/image
    assert not ok and "any license class" in why


def test_listen_only_labels():
    assert listen_only(7.171, "General") and not listen_only(14.230, "General")
