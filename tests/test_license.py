import pytest

from sstvmax.license import can_transmit, listen_only


@pytest.mark.parametrize("f", [14.230, 14.233, 21.340, 28.680, 3.845, 7.180, 7.175])
def test_general_allowed(f):
    assert can_transmit(f, "General")[0]


@pytest.mark.parametrize("f", [7.171, 7.173, 3.730, 14.200, 21.250])
def test_general_not_allowed(f):
    ok, why = can_transmit(f, "General")
    assert not ok and why


def test_extra_can_use_7171():
    assert can_transmit(7.171, "Extra")[0]
    assert can_transmit(7.171, "Advanced")[0]


def test_band_edge_counts_the_whole_signal():
    # USB dial 7.1735: signal 7.1746-7.1758 straddles the 7.175 General edge
    ok, why = can_transmit(7.1735, "General")
    assert not ok and "edge" in why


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
