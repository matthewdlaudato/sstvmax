"""Keep a saved password unreadable to other users and programs.

On Windows the password is encrypted with DPAPI (CryptProtectData), tied to
the logged-in Windows user, before it goes into the settings. Elsewhere it is
stored as-is (development machines); the prefix says which.
"""

from __future__ import annotations

import base64
import sys


def protect(secret: str) -> str:
    if not secret:
        return ""
    if sys.platform == "win32":
        return "dpapi:" + base64.b64encode(_dpapi(secret.encode("utf-8"), encrypt=True)).decode()
    return "plain:" + secret


def unprotect(stored: str) -> str:
    if not stored:
        return ""
    if stored.startswith("dpapi:"):
        if sys.platform != "win32":
            return ""
        try:
            return _dpapi(base64.b64decode(stored[6:]), encrypt=False).decode("utf-8")
        except (OSError, ValueError):
            return ""                      # e.g. settings copied from another user
    if stored.startswith("plain:"):
        return stored[6:]
    return ""


def _dpapi(data: bytes, encrypt: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data, len(data))
    src = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out = Blob()
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    fn = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
    CRYPTPROTECT_UI_FORBIDDEN = 0x01
    ok = fn(ctypes.byref(src), None, None, None, None, CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out))
    if not ok:
        raise OSError(ctypes.GetLastError(), "DPAPI failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)
