"""Credential-safe serialisation helpers.

Proxy credentials belong in the local store or the extension's own storage.
They must never be copied into generated extension files, exports, workspaces,
or logs.  These helpers are intentionally conservative: a proxy that carried a
username or password is marked ``authRequired`` after redaction so the UI can
tell the user why authentication will not work until they re-enter it.
"""

from __future__ import annotations

import copy
import re
from typing import Any, Dict, List

CREDENTIAL_KEYS = frozenset({"username", "password", "passwd", "credential", "credentials"})
_URL_WITH_CREDENTIALS = re.compile(
    r"(?i)\b(?:https?|socks|socks4|socks5|socks5h)://[^\s/:@" + "'" + r"]+"
    r"(?::[^\s/@" + "'" + r"]*)?@"
)
_URL_CREDENTIAL_PARTS = re.compile(
    r"(?i)\b(?P<scheme>(?:https?|socks|socks4|socks5|socks5h)://)"
    r"[^\s/:@" + "'" + r"]+(?::[^\s/@" + "'" + r"]*)?@"
    r"(?P<rest>[^\s" + "'" + r"\"]+)"
)


def _credential_key(key: Any) -> bool:
    return str(key).lower() in CREDENTIAL_KEYS


def redact_proxy(proxy: Any) -> Any:
    """Return a proxy copy without credentials, preserving an auth marker."""
    if not isinstance(proxy, dict):
        return redact_value(proxy)

    had_credentials = any(
        str(key).lower() in ("username", "password") and value not in (None, "")
        for key, value in proxy.items()
    )
    out: Dict[str, Any] = {}
    for key, value in proxy.items():
        if _credential_key(key):
            continue
        out[key] = redact_value(value)
    if had_credentials:
        out["authRequired"] = True
    return out


def redact_value(value: Any) -> Any:
    """Recursively redact credential-shaped keys and proxy payloads."""
    if isinstance(value, dict):
        out: Dict[str, Any] = {}
        for key, child in value.items():
            if _credential_key(key):
                continue
            if str(key).lower() == "proxy":
                out[key] = redact_proxy(child)
            else:
                out[key] = redact_value(child)
        return out
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, str):
        # A provider URL can hide in a free-text field; strip the userinfo
        # while keeping the endpoint readable.
        return _URL_CREDENTIAL_PARTS.sub(
            lambda match: match.group("scheme") + match.group("rest"), value
        )
    return copy.deepcopy(value)


def redact_persona(persona: Any) -> Any:
    """Return a persona safe for a generated mirror or an export."""
    return redact_value(persona)


def redact_overrides(overrides: Any) -> Any:
    """Redact every patch in an override map."""
    if not isinstance(overrides, dict):
        return {}
    return {name: redact_value(patch) for name, patch in overrides.items()}


def credential_paths(value: Any, path: str = "") -> List[str]:
    """Find non-empty credential values and credential-bearing URLs."""
    found: List[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            where = "%s.%s" % (path, key) if path else str(key)
            if _credential_key(key) and child not in (None, ""):
                found.append(where)
            found.extend(credential_paths(child, where))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            found.extend(credential_paths(child, "%s[%d]" % (path, index)))
    elif isinstance(value, str) and _URL_WITH_CREDENTIALS.search(value):
        found.append(path or "<string>")
    return found


def has_credentials(value: Any) -> bool:
    """True when a serialisable value still contains credential material."""
    return bool(credential_paths(value))
