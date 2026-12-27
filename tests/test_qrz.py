"""QRZ.com XML lookup, against canned replies (no network)."""

from datetime import datetime, timezone

import pytest

from sstvmax.credentials import forget, protect, unprotect
from sstvmax.logbook import Qso, adif_record
from sstvmax.overlay import expand
from sstvmax.qrz import QrzClient, QrzError, parse_callsign, parse_session

NS = 'xmlns="http://xmldata.qrz.com"'

LOGIN_OK = f"""<?xml version="1.0" ?>
<QRZDatabase version="1.34" {NS}>
  <Session><Key>abc123</Key><Count>12</Count>
  <SubExp>Wed Jan 1 12:34:03 2027</SubExp><GMTime>Sat Dec 26 20:00:00 2026</GMTime></Session>
</QRZDatabase>"""

LOGIN_BAD = f"""<?xml version="1.0" ?>
<QRZDatabase version="1.34" {NS}>
  <Session><Error>Username/password incorrect</Error></Session>
</QRZDatabase>"""

N0CALL = f"""<?xml version="1.0" ?>
<QRZDatabase version="1.34" {NS}>
  <Callsign>
    <call>N0CALL</call><fname>JOHN Q</fname><name>SAMPLE</name>
    <addr2>ALLENTOWN</addr2><state>PA</state><country>United States</country>
    <grid>FN20ip</grid>
  </Callsign>
  <Session><Key>abc123</Key></Session>
</QRZDatabase>"""

DX = f"""<?xml version="1.0" ?>
<QRZDatabase version="1.34" {NS}>
  <Callsign>
    <call>G0CALL</call><fname>Elizabeth</fname><name>Smith</name><nickname>Liz</nickname>
    <addr2>Leeds</addr2><country>England</country>
  </Callsign>
  <Session><Key>abc123</Key></Session>
</QRZDatabase>"""

NOT_FOUND = f"""<?xml version="1.0" ?>
<QRZDatabase version="1.34" {NS}>
  <Session><Error>Not found: K0NONE</Error><Key>abc123</Key></Session>
</QRZDatabase>"""

TIMEOUT = f"""<?xml version="1.0" ?>
<QRZDatabase version="1.34" {NS}>
  <Session><Error>Session Timeout</Error></Session>
</QRZDatabase>"""


class FakeQrz:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, params):
        self.calls.append(params)
        return self.replies.pop(0)


def test_parse_session():
    assert parse_session(LOGIN_OK) == ("abc123", "")
    assert parse_session(LOGIN_BAD) == ("", "Username/password incorrect")


def test_parse_us_station():
    info = parse_callsign(N0CALL)
    assert info.call == "N0CALL"
    assert info.name == "John"
    assert info.full_name == "John Q Sample"
    assert info.qth == "Allentown, PA"
    assert info.grid == "FN20ip"


def test_parse_prefers_nickname_and_keeps_case():
    info = parse_callsign(DX)
    assert info.name == "Liz"
    assert info.full_name == "Elizabeth Smith"
    assert info.qth == "Leeds, England"
    assert info.grid == ""
    assert "Leeds, England" in info.summary()


def test_lookup_logs_in_once_and_caches():
    fake = FakeQrz([LOGIN_OK, N0CALL])
    c = QrzClient("KC1VXV", "pw", fetch=fake)
    assert c.lookup("N0CALL").name == "John"
    assert c.lookup("N0CALL").name == "John"          # cached: no third request
    assert len(fake.calls) == 2
    assert fake.calls[0]["username"] == "KC1VXV"
    assert fake.calls[1] == {"s": "abc123", "callsign": "N0CALL", "agent": fake.calls[1]["agent"]}


def test_expired_session_logs_in_again():
    fake = FakeQrz([LOGIN_OK, TIMEOUT, LOGIN_OK, N0CALL])
    c = QrzClient("KC1VXV", "pw", fetch=fake)
    assert c.lookup("N0CALL").call == "N0CALL"
    assert len(fake.calls) == 4


def test_not_found_and_bad_login():
    c = QrzClient("KC1VXV", "pw", fetch=FakeQrz([LOGIN_OK, NOT_FOUND]))
    with pytest.raises(QrzError, match="Not found"):
        c.lookup("K0NONE")
    c = QrzClient("KC1VXV", "bad", fetch=FakeQrz([LOGIN_BAD]))
    with pytest.raises(QrzError, match="incorrect"):
        c.lookup("N0CALL")
    with pytest.raises(QrzError):
        QrzClient("", "", fetch=FakeQrz([])).login()


@pytest.fixture
def fake_keychain(monkeypatch):
    """A stand-in for the macOS Keychain, so tests never touch the real one."""
    import sys
    import types

    import sstvmax.credentials as cred

    store = {}
    errors = types.ModuleType("keyring.errors")

    class KeyringError(Exception):
        pass

    class PasswordDeleteError(KeyringError):
        pass

    errors.KeyringError = KeyringError
    kr = types.ModuleType("keyring")
    kr.errors = errors
    kr.set_password = lambda svc, name, pw: store.__setitem__((svc, name), pw)
    kr.get_password = lambda svc, name: store.get((svc, name))

    def delete(svc, name):
        if (svc, name) not in store:
            raise PasswordDeleteError(name)
        del store[(svc, name)]
    kr.delete_password = delete
    monkeypatch.setitem(sys.modules, "keyring", kr)
    monkeypatch.setitem(sys.modules, "keyring.errors", errors)
    monkeypatch.setattr(cred.sys, "platform", "darwin")
    return store


def test_password_round_trip(fake_keychain):
    assert unprotect(protect("s3cret pw")) == "s3cret pw"
    assert protect("") == "" and unprotect("") == ""
    assert unprotect("garbage") == ""


def test_keychain_holds_the_secret_not_the_settings(fake_keychain):
    stored = protect("s3cret pw", "qrz/pass")
    assert stored == "keychain:qrz/pass" and "s3cret" not in stored
    assert fake_keychain == {("SSTVMax", "qrz/pass"): "s3cret pw"}
    assert unprotect(protect("new pw", "qrz/pass")) == "new pw"      # replaced, not added
    assert len(fake_keychain) == 1
    forget(stored)
    assert fake_keychain == {} and unprotect(stored) == ""
    forget(stored)                                                   # gone already: no error
    assert protect("", "qrz/pass") == ""                             # clearing also deletes


def test_macros_and_log_fields():
    info = parse_callsign(N0CALL)
    vals = {"DX_CALL": "N0CALL", "DX_NAME": info.name, "DX_QTH": info.qth}
    assert expand("TNX {DX_NAME} IN {DX_QTH}", vals) == "TNX John IN Allentown, PA"
    assert expand("TNX {DX_NAME}", {}) == "TNX"                  # no lookup: tidy, no braces
    now = datetime(2026, 12, 26, 20, 0, tzinfo=timezone.utc)
    rec = adif_record(Qso("N0CALL", now, now, 14.230, "Martin 2",
                          name=info.full_name, qth=info.qth, grid=info.grid))
    assert "<NAME:13>John Q Sample" in rec
    assert "<QTH:13>Allentown, PA" in rec
    assert "<GRIDSQUARE:6>FN20ip" in rec


# ---------------------------------------------------------------- logbook upload
from sstvmax.qrz import QrzLogbook, parse_logbook_reply  # noqa: E402


def test_parse_logbook_reply():
    assert parse_logbook_reply("RESULT=OK&LOGID=130877825&COUNT=1") == {
        "RESULT": "OK", "LOGID": "130877825", "COUNT": "1"}
    r = parse_logbook_reply("RESULT=FAIL&REASON=wrong station_callsign & no luck\n")
    assert r["RESULT"] == "FAIL" and r["REASON"] == "wrong station_callsign & no luck"


def _book(reply):
    sent = []

    def post(fields):
        sent.append(fields)
        return reply
    return QrzLogbook(" KEY-1 ", post), sent


def test_logbook_insert_ok():
    book, sent = _book("RESULT=OK&LOGID=1&COUNT=1")
    assert book.insert("<CALL:4>W1CALL <EOR>") == "added"
    assert sent == [{"KEY": "KEY-1", "ACTION": "INSERT", "ADIF": "<CALL:4>W1CALL <EOR>"}]


def test_logbook_duplicate_is_not_an_error():
    assert _book("RESULT=REPLACE&LOGID=1&COUNT=1")[0].insert("x") == "already there"
    book, _ = _book("RESULT=FAIL&REASON=Unable to add QSO to database: duplicate&EXTENDED=")
    assert book.insert("x") == "already there"


def test_logbook_failures_raise():
    import pytest
    from sstvmax.qrz import QrzError
    with pytest.raises(QrzError, match="API key"):
        _book("RESULT=AUTH&REASON=invalid api key")[0].insert("x")
    with pytest.raises(QrzError, match="wrong station_callsign"):
        _book("RESULT=FAIL&REASON=wrong station_callsign for this logbook")[0].insert("x")
    with pytest.raises(QrzError, match="API key"):
        QrzLogbook("").insert("x")


def test_logbook_status():
    book, sent = _book("RESULT=OK&COUNT=42&DATA=CALLSIGN=KC1VXV&BOOKID=7")
    assert book.status() == "KC1VXV logbook, 42 QSOs"
    assert sent[0]["ACTION"] == "STATUS"
    assert _book("RESULT=OK")[0].status() == "Logbook found"
