"""Keep a saved password unreadable to other users and programs.

On Windows the password is encrypted with DPAPI (CryptProtectData), tied to
the logged-in Windows user, before it goes into the settings. On macOS it goes
into the user's login Keychain and the settings hold only a pointer to it.
Elsewhere it is stored as-is (development machines); the prefix says which.
"""

from __future__ import annotations

import base64
import sys


KEYCHAIN_SERVICE = "SSTVMax"


def protect(secret: str, name: str = "secret") -> str:
    """Return what to keep in the settings for `secret`. `name` labels the
    Keychain item on macOS (one item per name; saving again replaces it)."""
    if not secret:
        forget("keychain:" + name)
        return ""
    if sys.platform == "win32":
        return "dpapi:" + base64.b64encode(_dpapi(secret.encode("utf-8"), encrypt=True)).decode()
    if sys.platform == "darwin":
        import keyring
        keyring.set_password(KEYCHAIN_SERVICE, name, secret)
        return "keychain:" + name
    return "plain:" + secret


def forget(stored: str) -> None:
    """Delete the Keychain item behind a stored value, if there is one."""
    if stored and stored.startswith("keychain:") and sys.platform == "darwin":
        import keyring
        from keyring.errors import KeyringError
        try:
            keyring.delete_password(KEYCHAIN_SERVICE, stored[9:])
        except KeyringError:
            pass                                   # already gone


def unprotect(stored: str) -> str:
    if not stored:
        return ""
    if stored.startswith("keychain:"):
        if sys.platform != "darwin":
            return ""
        import keyring
        from keyring.errors import KeyringError
        try:
            return keyring.get_password(KEYCHAIN_SERVICE, stored[9:]) or ""
        except KeyringError:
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
