"""
MODULE: models.py — WEEK 1

PURPOSE
    The data model for one run: a discovered host, its evidence, run counters,
    and the final result object.

SPEC
    ARCHITECTURE.md section 5 (data model). Acceptance: tests/test_models.py.

WHAT TO IMPLEMENT
    utcnow() -> datetime
      Current time as a timezone-aware UTC datetime.

    class DiscoveryMethod — string enum with exactly:
      PASSIVE = "passive"
      BRUTEFORCE = "bruteforce"

    class Evidence — immutable dataclass (frozen, slots).
      Fields: source (str), detail (str, default empty).
      Method to_dict() returns {"source": ..., "detail": ...}.

    class Subdomain — dataclass (slots).
      Fields, in this order:
        host (str)
        method (DiscoveryMethod)
        source (str)
        first_seen (datetime, default utcnow)
        last_seen (datetime, default utcnow)
        resolved (bool, False)
        addresses (set of str, empty)
        cnames (set of str, empty)
        wildcard (bool, False)
        evidence (list of Evidence, empty)

      Property key: host lower-cased with trailing dots removed. This is the
      de-duplication identity.

      Method merge(other) -> bool:
        - union addresses and cnames;
        - OR the resolved and wildcard flags;
        - advance last_seen to the later timestamp;
        - append evidence entries only when not already present;
        - keep the original method and source labels.
        Return True only when resolved, wildcard, addresses, cnames, or the
        number of evidence entries changed.

      Method to_dict() -> dict with exactly these keys:
        host, method (enum string), source, first_seen and last_seen (ISO 8601),
        resolved, addresses and cnames (sorted lists), wildcard,
        evidence (list of dicts).

    class RunStats — dataclass (slots).
      Fields: passive_found, active_found, resolved, wildcard_filtered,
      out_of_scope (int, default 0); errors (list of dict); started_at
      (datetime, default utcnow); finished_at (datetime or None).
      finish(): set finished_at to now.
      Property duration_seconds: non-negative seconds between the timestamps.
      add_error(stage, source, exc): append {"stage", "source", "type", "error"}.
        For an exception, type is the class name and error its message. For a
        string, type is "Error".
      to_dict(): duration rounded to 3 decimals, all counters, a copy of errors.

    class EnumerationResult — dataclass (slots).
      Fields: domain, subdomains (list), stats (dict), errors (list),
      started_at and finished_at (datetime).
      to_dict(): domain, ISO timestamps, stats, errors, serialized subdomains.

CONSTRAINTS
    Standard library only. Keep every field and method name exactly as written.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum


def utcnow() -> datetime:
    """Return the current time as a timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


class DiscoveryMethod(str, Enum):
    """How a hostname was discovered."""

    PASSIVE = "passive"
    BRUTEFORCE = "bruteforce"


@dataclass(frozen=True, slots=True)
class Evidence:
    """Immutable record of where and how a hostname was observed."""

    source: str
    detail: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"source": self.source, "detail": self.detail}


@dataclass(slots=True)
class Subdomain:
    """One discovered hostname and everything known about it."""

    host: str
    method: DiscoveryMethod
    source: str
    first_seen: datetime = field(default_factory=utcnow)
    last_seen: datetime = field(default_factory=utcnow)
    resolved: bool = False
    addresses: set[str] = field(default_factory=set)
    cnames: set[str] = field(default_factory=set)
    wildcard: bool = False
    evidence: list[Evidence] = field(default_factory=list)

    @property
    def key(self) -> str:
        """De-duplication identity: lower-cased host without trailing dots."""
        return self.host.lower().rstrip(".")

    def merge(self, other: Subdomain) -> bool:
        """Combine ``other`` into this record, keeping the first provenance.

        Returns ``True`` when the DNS answers, the resolved/wildcard flags, or
        the evidence list changed.
        """
        changed = False

        new_addresses = other.addresses - self.addresses
        if new_addresses:
            self.addresses |= new_addresses
            changed = True

        new_cnames = other.cnames - self.cnames
        if new_cnames:
            self.cnames |= new_cnames
            changed = True

        if other.resolved and not self.resolved:
            self.resolved = True
            changed = True

        if other.wildcard and not self.wildcard:
            self.wildcard = True
            changed = True

        if other.last_seen > self.last_seen:
            self.last_seen = other.last_seen

        for entry in other.evidence:
            if entry not in self.evidence:
                self.evidence.append(entry)
                changed = True

        return changed

    def to_dict(self) -> dict[str, object]:
        method = self.method.value if isinstance(self.method, DiscoveryMethod) else str(self.method)
        return {
            "host": self.host,
            "method": method,
            "source": self.source,
            "first_seen": self.first_seen.isoformat(),
            "last_seen": self.last_seen.isoformat(),
            "resolved": self.resolved,
            "addresses": sorted(self.addresses),
            "cnames": sorted(self.cnames),
            "wildcard": self.wildcard,
            "evidence": [entry.to_dict() for entry in self.evidence],
        }


@dataclass(slots=True)
class RunStats:
    """Counters, isolated errors, and timing for one enumeration run."""

    passive_found: int = 0
    active_found: int = 0
    resolved: int = 0
    wildcard_filtered: int = 0
    out_of_scope: int = 0
    errors: list[dict[str, str]] = field(default_factory=list)
    started_at: datetime = field(default_factory=utcnow)
    finished_at: datetime | None = None

    def finish(self) -> None:
        """Mark the run as finished."""
        self.finished_at = utcnow()

    @property
    def duration_seconds(self) -> float:
        """Elapsed seconds, never negative."""
        end = self.finished_at or utcnow()
        return max(0.0, (end - self.started_at).total_seconds())

    def add_error(self, stage: str, source: str, exc: object) -> None:
        """Record an isolated error without aborting the run."""
        if isinstance(exc, BaseException):
            error_type = type(exc).__name__
            message = str(exc)
        else:
            error_type = "Error"
            message = str(exc)
        self.errors.append(
            {
                "stage": stage,
                "source": source,
                "type": error_type,
                "error": message,
            }
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "passive_found": self.passive_found,
            "active_found": self.active_found,
            "resolved": self.resolved,
            "wildcard_filtered": self.wildcard_filtered,
            "out_of_scope": self.out_of_scope,
            "errors": [dict(entry) for entry in self.errors],
            "duration_seconds": round(self.duration_seconds, 3),
        }


@dataclass(slots=True)
class EnumerationResult:
    """Final bundle returned by the engine and consumed by the writers."""

    domain: str
    subdomains: list[Subdomain]
    stats: dict[str, object]
    errors: list[dict[str, str]]
    started_at: datetime
    finished_at: datetime

    def to_dict(self) -> dict[str, object]:
        return {
            "domain": self.domain,
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat(),
            "stats": dict(self.stats),
            "errors": [dict(entry) for entry in self.errors],
            "subdomains": [item.to_dict() for item in self.subdomains],
        }
