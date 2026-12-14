"""
MODULE: http.py — WEEK 2

PURPOSE
    One small shared HTTP client for the passive sources, with retries and a
    timeout. Vhost probing and rate limiting are out of scope.

SPEC
    ARCHITECTURE.md section 6 (HTTP). Acceptance: verified by the Week 3 source
    tests with a fake client, plus the manual smoke test in the plan.

WHAT TO IMPLEMENT
    Retryable status codes: 429, 500, 502, 503, 504.

    class HttpClient
      Constructor: HttpClient(*, timeout=20.0, retries=2). Store the settings.
      Keep the httpx client lazy and create it on first use.

      Import httpx lazily. When it is missing, raise MissingDependency with an
      install hint.

      Build the client with the timeout, follow_redirects enabled, and a
      User-Agent header "Subrecon/0.1 (+authorized-recon)".

      async get_text(url, *, params=None, headers=None) -> str
        GET the URL. Retry transport errors and retryable statuses up to the
        configured number of retries, sleeping 0.5 seconds before each retry.
        Raise for a non-success status and return the response text.

      async get_json(url, *, params=None, headers=None) -> parsed JSON
        Same retry behavior, returning parsed JSON.

      async aclose()
        Close the underlying client when it exists. Safe to call twice.

CONSTRAINTS
    Sources may receive a fake object with only get_text and get_json, so the
    source code must not depend on any other attribute.
"""

from __future__ import annotations

import asyncio
from typing import Any

from .exceptions import MissingDependency

RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})
RETRY_DELAY_SECONDS = 0.5
USER_AGENT = "Subrecon/0.1 (+authorized-recon)"


class HttpClient:
    """Thin async wrapper around one lazily created ``httpx.AsyncClient``."""

    def __init__(self, *, timeout: float = 20.0, retries: int = 2) -> None:
        self.timeout = timeout
        self.retries = max(0, retries)
        self._httpx: Any = None
        self._client: Any = None

    def _get_client(self) -> Any:
        """Create the underlying client on first use."""
        if self._client is not None:
            return self._client

        try:
            import httpx
        except ImportError as exc:  # pragma: no cover - depends on environment
            raise MissingDependency(
                "httpx is required; install it with: pip install httpx"
            ) from exc

        self._httpx = httpx
        self._client = httpx.AsyncClient(
            timeout=self.timeout,
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT},
        )
        return self._client

    async def _request(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        """GET *url*, retrying transport errors and retryable statuses."""
        client = self._get_client()
        httpx = self._httpx

        for attempt in range(self.retries + 1):
            try:
                response = await client.get(url, params=params, headers=headers)
            except httpx.TransportError:
                if attempt < self.retries:
                    await asyncio.sleep(RETRY_DELAY_SECONDS)
                    continue
                raise

            if response.status_code in RETRYABLE_STATUS and attempt < self.retries:
                await asyncio.sleep(RETRY_DELAY_SECONDS)
                continue

            response.raise_for_status()
            return response

        raise AssertionError("unreachable")  # pragma: no cover

    async def get_text(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> str:
        """GET *url* and return the response body as text."""
        response = await self._request(url, params=params, headers=headers)
        return response.text

    async def get_json(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        """GET *url* and return the parsed JSON body."""
        response = await self._request(url, params=params, headers=headers)
        return response.json()

    async def aclose(self) -> None:
        """Close the underlying client if it was created. Safe to call twice."""
        client = self._client
        if client is not None:
            self._client = None
            await client.aclose()
