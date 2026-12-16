"""
MODULE: sources.py — WEEK 3

PURPOSE
    Three passive providers in one small module. Each function asks a public
    service for names and returns Subdomain records; the engine owns scope,
    de-duplication and verification.

SPEC
    ARCHITECTURE.md section 3 (passive sources). Acceptance: tests/test_sources.py.

WHAT TO IMPLEMENT
    A private helper _make(host, source, detail) -> Subdomain or None
      Normalize with clean_host, return None for an invalid hostname, otherwise
      build a Subdomain with method PASSIVE, the given source, and one Evidence
      entry. Every provider uses this helper.

    async crtsh(domain, http) -> list of Subdomain
      GET https://crt.sh/ with params q = "%.<domain>" and output = "json"
      using http.get_json.
      On any request error, log a warning and return an empty list.
      The payload must be a list. For each dict entry read name_value; skip
      non-strings. Split on newlines, skip candidates starting with "*.",
      normalize and validate, and drop duplicates.
      Detail: "certificate transparency".

    async otx(domain, http) -> list of Subdomain
      GET
      https://otx.alienvault.com/api/v1/indicators/domain/<domain>/passive_dns
      with http.get_json. On error, log and return empty.
      The payload must be a dict; read its passive_dns list.
      For each dict record read hostname; ignore non-strings, invalid names,
      "*", and duplicates. Detail: "OTX passive DNS".

    async hackertarget(domain, http) -> list of Subdomain
      GET https://api.hackertarget.com/hostsearch/ with params q = domain
      using http.get_text. On error, log and return empty.
      Treat the response as an error and return empty when it contains
      "api count exceeded" (case-insensitive), or when the first non-empty line
      has no comma and starts with "error".
      Otherwise split each "host,ip" line, normalize and validate the host,
      drop duplicates. Detail: "hostsearch".

    SOURCES = {"crtsh": crtsh, "otx": otx, "hackertarget": hackertarget}

CONSTRAINTS
    Never raise for a provider failure: log and return an empty list.
    Never fetch a URL supplied by provider data. Never log credentials.
"""

from __future__ import annotations

import logging

from .models import DiscoveryMethod, Evidence, Subdomain
from .scope import clean_host, is_hostname

logger = logging.getLogger(__name__)


def _make(host: object, source: str, detail: str) -> Subdomain | None:
    """Normalize *host* and build a passive ``Subdomain``, or return ``None``."""
    if not isinstance(host, str):
        return None
    normalized = clean_host(host)
    if not is_hostname(normalized):
        return None
    return Subdomain(
        host=normalized,
        method=DiscoveryMethod.PASSIVE,
        source=source,
        evidence=[Evidence(source=source, detail=detail)],
    )


def _add_unique(
    results: list[Subdomain], seen: set[str], record: Subdomain | None
) -> None:
    """Append *record* when it is new, de-duplicating on ``record.key``."""
    if record is None or record.key in seen:
        return
    seen.add(record.key)
    results.append(record)


async def crtsh(domain: str, http) -> list[Subdomain]:
    """Fetch hostnames from crt.sh certificate transparency logs."""
    source = "crtsh"
    detail = "certificate transparency"
    try:
        payload = await http.get_json(
            "https://crt.sh/",
            params={"q": f"%.{domain}", "output": "json"},
        )
    except Exception as exc:  # noqa: BLE001 - provider failures are isolated
        logger.warning("crtsh request failed for %s: %s", domain, exc)
        return []

    if not isinstance(payload, list):
        logger.warning("crtsh returned an unexpected payload for %s", domain)
        return []

    results: list[Subdomain] = []
    seen: set[str] = set()
    for entry in payload:
        if not isinstance(entry, dict):
            continue
        name_value = entry.get("name_value")
        if not isinstance(name_value, str):
            continue
        for candidate in name_value.splitlines():
            candidate = candidate.strip()
            if not candidate or candidate.startswith("*."):
                continue
            _add_unique(results, seen, _make(candidate, source, detail))
    return results


async def otx(domain: str, http) -> list[Subdomain]:
    """Fetch hostnames from AlienVault OTX passive DNS."""
    source = "otx"
    detail = "OTX passive DNS"
    url = (
        "https://otx.alienvault.com/api/v1/indicators/domain/"
        f"{domain}/passive_dns"
    )
    try:
        payload = await http.get_json(url)
    except Exception as exc:  # noqa: BLE001 - provider failures are isolated
        logger.warning("otx request failed for %s: %s", domain, exc)
        return []

    if not isinstance(payload, dict):
        logger.warning("otx returned an unexpected payload for %s", domain)
        return []

    records = payload.get("passive_dns")
    if not isinstance(records, list):
        logger.warning("otx payload missing passive_dns for %s", domain)
        return []

    results: list[Subdomain] = []
    seen: set[str] = set()
    for record in records:
        if not isinstance(record, dict):
            continue
        hostname = record.get("hostname")
        if not isinstance(hostname, str) or hostname.strip() == "*":
            continue
        _add_unique(results, seen, _make(hostname, source, detail))
    return results


async def hackertarget(domain: str, http) -> list[Subdomain]:
    """Fetch hostnames from the HackerTarget hostsearch API."""
    source = "hackertarget"
    detail = "hostsearch"
    try:
        text = await http.get_text(
            "https://api.hackertarget.com/hostsearch/",
            params={"q": domain},
        )
    except Exception as exc:  # noqa: BLE001 - provider failures are isolated
        logger.warning("hackertarget request failed for %s: %s", domain, exc)
        return []

    if not isinstance(text, str):
        logger.warning("hackertarget returned an unexpected payload for %s", domain)
        return []

    if "api count exceeded" in text.lower():
        logger.warning("hackertarget quota exceeded for %s", domain)
        return []

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if lines and "," not in lines[0] and lines[0].lower().startswith("error"):
        logger.warning("hackertarget returned an error for %s: %s", domain, lines[0])
        return []

    results: list[Subdomain] = []
    seen: set[str] = set()
    for line in lines:
        if "," not in line:
            continue
        host = line.split(",", 1)[0]
        _add_unique(results, seen, _make(host, source, detail))
    return results


SOURCES = {"crtsh": crtsh, "otx": otx, "hackertarget": hackertarget}
