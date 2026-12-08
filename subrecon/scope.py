"""
Host normalization and engagement scope checks.

Every candidate hostname passes through this module before it can enter the
result set. The module is pure and offline: it never performs network access
and only depends on the standard library.

Public functions:
    clean_host(value) -> str
    is_hostname(value) -> bool
    in_scope(host, domain, include=(), exclude=()) -> bool
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from fnmatch import fnmatchcase

_GLOB_CHARS = ("*", "?", "[")
_LABEL_RE = re.compile(r"[a-z0-9_-]+")
_MAX_HOST_LEN = 253
_MAX_LABEL_LEN = 63


def _strip_wrapping(value: str) -> str:
    """Strip whitespace, then matching surrounding quotes, then whitespace."""
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        text = text[1:-1]
    return text.strip()


def _idna_encode(text: str) -> str:
    """Encode to ASCII with the IDNA codec, keeping the input on failure."""
    try:
        return text.encode("idna").decode("ascii")
    except (UnicodeError, ValueError):
        return text


def clean_host(value: str) -> str:
    """Normalize a URL, hostname, or wildcard entry to a bare hostname.

    Empty or unusable input yields an empty string; this function never raises.
    """
    if not value:
        return ""

    text = _strip_wrapping(str(value)).lower()
    if not text:
        return ""

    if "://" in text:
        text = text.split("://", 1)[1]
    text = text.split("/", 1)[0]

    if "@" in text:
        text = text.rsplit("@", 1)[1]

    if text.startswith("[") and "]" in text:
        # Bracketed IPv6 literal: unwrap and ignore any trailing port.
        text = text[1 : text.index("]")]
    elif text.count(":") == 1:
        host_part, _, port = text.partition(":")
        if port.isdigit():
            text = host_part

    while text.startswith("*."):
        text = text[2:]
    text = text.strip(".")
    if not text:
        return ""

    return _idna_encode(text)


def is_hostname(value: str) -> bool:
    """Return True when the cleaned value is a plausible DNS name."""
    host = clean_host(value)
    if not host or len(host) > _MAX_HOST_LEN or " " in host:
        return False

    for label in host.split("."):
        if not 1 <= len(label) <= _MAX_LABEL_LEN:
            return False
        if label.startswith("-") or label.endswith("-"):
            return False
        if not _LABEL_RE.fullmatch(label):
            return False

    return True


def _normalize_pattern(pattern: str) -> str:
    """Lower-case a scope pattern without destroying its glob characters."""
    return _strip_wrapping(str(pattern)).lower().strip(".")


def _matches_pattern(host: str, pattern: str) -> bool:
    """Return True when a normalized host matches one scope pattern."""
    text = _normalize_pattern(pattern)
    if not text:
        return False

    if text.startswith("*."):
        # "*.suffix" covers the bare parent and its subdomains.
        suffix = text[2:].strip(".")
        return bool(suffix) and (host == suffix or host.endswith("." + suffix))

    if any(char in text for char in _GLOB_CHARS):
        return fnmatchcase(host, text)

    return host == text or host.endswith("." + text)


def in_scope(
    host: str,
    domain: str,
    include: Iterable[str] = (),
    exclude: Iterable[str] = (),
) -> bool:
    """Decide whether *host* belongs to the engagement for *domain*.

    The apex and any subdomain of *domain* are in scope. Patterns in *include*
    can add hosts outside the suffix; patterns in *exclude* always win.
    """
    host = clean_host(host)
    domain = clean_host(domain)
    if not host:
        return False

    matched = bool(domain) and (host == domain or host.endswith("." + domain))
    if not matched:
        matched = any(_matches_pattern(host, pattern) for pattern in include)

    if any(_matches_pattern(host, pattern) for pattern in exclude):
        return False

    return matched
