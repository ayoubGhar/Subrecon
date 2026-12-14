"""
MODULE: dns.py — WEEK 2

PURPOSE
    Async DNS resolution and wildcard detection. Brute-force and verification
    both use this module.

SPEC
    ARCHITECTURE.md sections 3 and 7 (DNS and wildcard). Acceptance:
    tests/test_dns.py plus the manual DNS check in the plan.

WHAT TO IMPLEMENT
    class Resolution — dataclass (slots).
      Fields: host (str); addresses (set of str); cnames (set of str).
      Property resolved: True when addresses or cnames is non-empty.

    class Resolver
      Constructor: Resolver(servers=None, *, timeout=3.0, attempts=2).
      Default servers are 1.1.1.1, 8.8.8.8 and 9.9.9.9.
      Build one dnspython async resolver lazily with configure=False, all the
      servers as nameservers, the timeout, and lifetime 1.5 times the timeout.
      Raise MissingDependency when dnspython is missing.

      async resolve(host, rdtype="A") -> list of str
        Normalize the host with clean_host. Return empty for an empty host.
        Try up to attempts times. NXDOMAIN and NoAnswer return empty
        immediately. Timeouts and other DNS errors are retried.
        Return the answer strings with trailing dots removed; return empty when
        there is no answer set.

      async resolve_host(host) -> Resolution
        Resolve A, AAAA and CNAME concurrently with gather and
        return_exceptions=True. Merge CNAME answers into cnames and A/AAAA into
        addresses. Ignore failed queries.

    class WildcardInfo — dataclass (slots).
      Fields: enabled (bool, False); addresses (set); cnames (set);
      samples (list of str).
      matches(addresses, cnames) -> bool:
        False when disabled; otherwise True when the supplied addresses or
        CNAMEs intersect the baseline sets.

    async detect_wildcard(resolver, domain, samples=3) -> WildcardInfo
      Query the requested number of random "subrecon-<hex>.domain" labels
      with resolver.resolve_host, concurrently, tolerating failures. Union all
      answers, record the labels, and set enabled when at least one address or
      CNAME was seen.

CONSTRAINTS
    Import dnspython lazily. Never raise for NXDOMAIN or timeouts.
"""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from .exceptions import MissingDependency
from .scope import clean_host

DEFAULT_SERVERS = ("1.1.1.1", "8.8.8.8", "9.9.9.9")


@dataclass(slots=True)
class Resolution:
    """The DNS answers observed for one hostname."""

    host: str
    addresses: set[str] = field(default_factory=set)
    cnames: set[str] = field(default_factory=set)

    @property
    def resolved(self) -> bool:
        """True when at least one address or CNAME was observed."""
        return bool(self.addresses or self.cnames)


class Resolver:
    """Async DNS resolver over a set of public nameservers."""

    def __init__(
        self,
        servers: Iterable[str] | None = None,
        *,
        timeout: float = 3.0,
        attempts: int = 2,
    ) -> None:
        self.servers = list(servers) if servers else list(DEFAULT_SERVERS)
        self.timeout = timeout
        self.attempts = max(1, attempts)
        self._dns: Any = None
        self._resolver: Any = None

    def _get_resolver(self) -> Any:
        """Create the dnspython async resolver on first use."""
        if self._resolver is not None:
            return self._resolver

        try:
            import dns.asyncresolver
            import dns.exception
            import dns.resolver
        except ImportError as exc:  # pragma: no cover - depends on environment
            raise MissingDependency(
                "dnspython is required; install it with: pip install dnspython"
            ) from exc

        resolver = dns.asyncresolver.Resolver(configure=False)
        resolver.nameservers = self.servers
        resolver.timeout = self.timeout
        resolver.lifetime = self.timeout * 1.5

        self._dns = dns
        self._resolver = resolver
        return resolver

    async def resolve(self, host: str, rdtype: str = "A") -> list[str]:
        """Resolve one record type, returning answer strings or an empty list."""
        name = clean_host(host)
        if not name:
            return []

        resolver = self._get_resolver()
        dns = self._dns

        for attempt in range(self.attempts):
            try:
                answer = await resolver.resolve(name, rdtype)
            except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
                return []
            except dns.exception.DNSException:
                if attempt + 1 < self.attempts:
                    continue
                return []

            return [str(rdata).rstrip(".") for rdata in answer]

        return []

    async def resolve_host(self, host: str) -> Resolution:
        """Resolve A, AAAA, and CNAME records concurrently for *host*."""
        name = clean_host(host)
        resolution = Resolution(host=name)
        if not name:
            return resolution

        results = await asyncio.gather(
            self.resolve(name, "A"),
            self.resolve(name, "AAAA"),
            self.resolve(name, "CNAME"),
            return_exceptions=True,
        )

        for rdtype, result in zip(("A", "AAAA", "CNAME"), results):
            if isinstance(result, BaseException):
                continue
            answers = {str(item).rstrip(".") for item in result if item}
            if rdtype == "CNAME":
                resolution.cnames |= answers
            else:
                resolution.addresses |= answers

        return resolution


@dataclass(slots=True)
class WildcardInfo:
    """Baseline answers observed for random labels under a domain."""

    enabled: bool = False
    addresses: set[str] = field(default_factory=set)
    cnames: set[str] = field(default_factory=set)
    samples: list[str] = field(default_factory=list)

    def matches(self, addresses: Iterable[str], cnames: Iterable[str]) -> bool:
        """True when the answers intersect the wildcard baseline."""
        if not self.enabled:
            return False
        return bool(self.addresses & set(addresses) or self.cnames & set(cnames))


async def detect_wildcard(
    resolver: Any,
    domain: str,
    samples: int = 3,
) -> WildcardInfo:
    """Probe random labels under *domain* to detect a wildcard DNS record."""
    base = clean_host(domain)
    info = WildcardInfo()
    if not base or samples <= 0:
        return info

    labels = [f"subrecon-{secrets.token_hex(4)}.{base}" for _ in range(samples)]
    results = await asyncio.gather(
        *(resolver.resolve_host(label) for label in labels),
        return_exceptions=True,
    )

    info.samples = labels
    for result in results:
        if isinstance(result, BaseException):
            continue
        info.addresses |= result.addresses
        info.cnames |= result.cnames

    info.enabled = bool(info.addresses or info.cnames)
    return info
