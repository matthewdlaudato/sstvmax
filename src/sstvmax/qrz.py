"""QRZ.com XML lookup: call sign -> name, location, grid.

Uses the QRZ XML data service (https://www.qrz.com/XML/current_spec.html):
log in once with the user's QRZ username and password to get a session key,
then look up calls with it. Full details need a QRZ XML subscription; without
one QRZ returns fewer fields, and whatever comes back is used.

Network calls block; the GUI runs them on a worker thread.
"""

from __future__ import annotations

import re
import threading
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from . import __version__

URL = "https://xmldata.qrz.com/xml/current/"
AGENT = f"SSTVMax{__version__}"
TIMEOUT_S = 10.0


class QrzError(Exception):
    """Login failed, call not found, or the service couldn't be reached."""


@dataclass
class QrzInfo:
    call: str
    name: str = ""         # what you'd call them: nickname, else first given name
    full_name: str = ""
    qth: str = ""          # "Mesa, AZ" or "Leeds, England"
    grid: str = ""
    country: str = ""

    def summary(self) -> str:
        return "  ·  ".join(x for x in (self.full_name or self.name, self.qth, self.grid) if x)


def _strip_ns(root: ET.Element) -> ET.Element:
    for el in root.iter():
        if "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    return root


def _text(parent: ET.Element | None, tag: str) -> str:
    if parent is None:
        return ""
    el = parent.find(tag)
    return (el.text or "").strip() if el is not None else ""


def _title(s: str) -> str:
    """'FRED L' -> 'Fred L'; leaves mixed case (e.g. 'McDonald') alone."""
    return s.title() if s.isupper() or s.islower() else s


def parse_session(xml: str) -> tuple[str, str]:
    """-> (session key or "", error message or "")."""
    root = _strip_ns(ET.fromstring(xml))
    s = root.find("Session")
    return _text(s, "Key"), _text(s, "Error")


def parse_callsign(xml: str) -> QrzInfo | None:
    root = _strip_ns(ET.fromstring(xml))
    c = root.find("Callsign")
    if c is None:
        return None
    fname, last, nick = _text(c, "fname"), _text(c, "name"), _text(c, "nickname")
    first = fname.split()[0] if fname else ""
    name = _title(nick or first)
    full = " ".join(_title(x) for x in (fname, last) if x)
    city, state, country = _text(c, "addr2"), _text(c, "state"), _text(c, "country")
    place = state if (state and country in ("United States", "USA", "Canada")) else country
    qth = ", ".join(_title(x) if x != state else x for x in (city, place) if x)
    return QrzInfo(call=_text(c, "call").upper(), name=name, full_name=full,
                   qth=qth, grid=_text(c, "grid"), country=country)


def _get(params: dict[str, str]) -> str:
    url = URL + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": AGENT})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            return r.read().decode("utf-8", errors="replace")
    except OSError as e:
        raise QrzError(f"Couldn't reach QRZ.com: {e}") from e


class QrzClient:
    """Thread-safe; keeps the session key and a cache of looked-up calls."""

    def __init__(self, username: str, password: str, fetch=_get):
        self.username = username.strip()
        self.password = password
        self._fetch = fetch
        self._key = ""
        self._cache: dict[str, QrzInfo] = {}
        self._lock = threading.Lock()

    def login(self) -> str:
        """Log in; returns QRZ's session details (e.g. subscription expiry) for display."""
        if not self.username or not self.password:
            raise QrzError("Enter your QRZ.com username and password")
        xml = self._fetch({"username": self.username, "password": self.password, "agent": AGENT})
        try:
            key, err = parse_session(xml)
            sub = _text(_strip_ns(ET.fromstring(xml)).find("Session"), "SubExp")
        except ET.ParseError as e:
            raise QrzError(f"Unexpected reply from QRZ.com: {e}") from e
        if not key:
            raise QrzError(err or "QRZ.com login failed")
        self._key = key
        return sub

    def lookup(self, call: str) -> QrzInfo:
        call = call.strip().upper()
        with self._lock:
            if call in self._cache:
                return self._cache[call]
            for attempt in range(2):
                if not self._key:
                    self.login()
                xml = self._fetch({"s": self._key, "callsign": call, "agent": AGENT})
                try:
                    info = parse_callsign(xml)
                    _, err = parse_session(xml)
                except ET.ParseError as e:
                    raise QrzError(f"Unexpected reply from QRZ.com: {e}") from e
                if info is not None:
                    self._cache[call] = info
                    return info
                if err and ("session" in err.lower() or "key" in err.lower()) and attempt == 0:
                    self._key = ""          # expired: log in again and retry once
                    continue
                raise QrzError(err or f"{call} not found")
        raise QrzError(f"{call} not found")


# ---------------------------------------------------------------- logbook upload
#
# The QRZ Logbook API (https://www.qrz.com/docs/logbook/QRZLogbookAPI.html):
# POST form fields KEY (the logbook's own API key, from the logbook's settings
# on QRZ.com; not the login) and ACTION; INSERT also takes ADIF (one record).
# Replies are name=value pairs, e.g. "RESULT=OK&LOGID=130877825&COUNT=1";
# RESULT is OK, REPLACE (a duplicate, overwritten), FAIL or AUTH, with REASON
# on failure. Inserting needs a QRZ subscription.

LOGBOOK_URL = "https://logbook.qrz.com/api"
LOGBOOK_AGENT = f"SSTVMax/{__version__}"


def parse_logbook_reply(text: str) -> dict[str, str]:
    """'RESULT=FAIL&REASON=wrong key' -> {'RESULT': 'FAIL', 'REASON': 'wrong key'}.

    Values can contain '&' (REASON text, ADIF in DATA), so a field only starts at
    '&NAME=' where NAME is an upper-case word."""
    out: dict[str, str] = {}
    for part in re.split(r"&(?=[A-Z_]+=)", text.strip()):
        name, _, value = part.partition("=")
        out[name.strip().upper()] = urllib.parse.unquote_plus(value).strip()
    return out


def _post(fields: dict[str, str]) -> str:
    data = urllib.parse.urlencode(fields).encode("utf-8")
    req = urllib.request.Request(LOGBOOK_URL, data=data, headers={"User-Agent": LOGBOOK_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            return r.read().decode("utf-8", errors="replace")
    except OSError as e:
        raise QrzError(f"Couldn't reach the QRZ.com logbook: {e}") from e


def _reason(reply: dict[str, str]) -> str:
    result, reason = reply.get("RESULT", ""), reply.get("REASON", "")
    if result == "AUTH" or "invalid api key" in reason.lower():
        return "QRZ didn't accept the logbook API key" + (f" ({reason})" if reason else "")
    return reason or f"QRZ logbook said {result or 'nothing'}"


class QrzLogbook:
    """Sends logged contacts to one QRZ.com logbook, identified by its API key."""

    def __init__(self, key: str, post=_post):
        self.key = key.strip()
        self._post = post

    def status(self) -> str:
        """Check the key; returns e.g. 'KC1VXV logbook, 123 QSOs' for display."""
        if not self.key:
            raise QrzError("Enter your QRZ logbook API key")
        r = parse_logbook_reply(self._post({"KEY": self.key, "ACTION": "STATUS"}))
        if r.get("RESULT") != "OK":
            raise QrzError(_reason(r))
        # STATUS details come in DATA, possibly as nested name=value pairs that the
        # split above has already spread into r; look in both.
        r.update(parse_logbook_reply(r.get("DATA", "").replace("&amp;", "&")))
        call = r.get("CALLSIGN", "")
        count = r.get("COUNT") or r.get("TOTAL_QSOS", "")
        bits = [f"{call} logbook" if call else "Logbook found"]
        if count:
            bits.append(f"{count} QSOs")
        return ", ".join(bits)

    def insert(self, adif: str) -> str:
        """Add one ADIF record. Returns 'added' or 'already there' (a duplicate
        QRZ refused or replaced); raises QrzError otherwise."""
        if not self.key:
            raise QrzError("Enter your QRZ logbook API key")
        r = parse_logbook_reply(self._post({"KEY": self.key, "ACTION": "INSERT", "ADIF": adif}))
        result = r.get("RESULT", "")
        if result == "OK":
            return "added"
        if result == "REPLACE" or "duplicate" in r.get("REASON", "").lower():
            return "already there"
        raise QrzError(_reason(r))
