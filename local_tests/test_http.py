"""Local tests for subrecon.http (not part of the 22 acceptance tests).

Run with:
    python -m pytest local_tests/test_http.py -q
"""

from __future__ import annotations

import asyncio
import sys

import httpx
import pytest

from subrecon.exceptions import MissingDependency
from subrecon.http import RETRYABLE_STATUS, USER_AGENT, HttpClient


def make_client(handler, *, retries: int = 2) -> HttpClient:
    """Build an HttpClient backed by an httpx.MockTransport."""
    http = HttpClient(timeout=5, retries=retries)
    http._httpx = httpx
    http._client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        headers={"User-Agent": USER_AGENT},
    )
    return http


def test_lazy_client_and_aclose_is_idempotent() -> None:
    http = HttpClient()
    assert http._client is None

    async def main() -> None:
        await http.aclose()
        await http.aclose()

    asyncio.run(main())


def test_get_text_returns_text_and_sends_user_agent() -> None:
    seen_headers = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.update(request.headers)
        return httpx.Response(200, text="hello")

    async def main() -> str:
        http = make_client(handler)
        try:
            return await http.get_text(
                "https://example.test/page",
                params={"q": "1"},
                headers={"X-Test": "yes"},
            )
        finally:
            await http.aclose()

    assert asyncio.run(main()) == "hello"
    assert seen_headers["user-agent"] == USER_AGENT
    assert seen_headers["x-test"] == "yes"


def test_get_json_returns_parsed_json() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"passive_dns": [{"hostname": "a.example.com"}]})

    async def main():
        http = make_client(handler)
        try:
            return await http.get_json("https://example.test/api")
        finally:
            await http.aclose()

    assert asyncio.run(main()) == {"passive_dns": [{"hostname": "a.example.com"}]}


def test_retries_retryable_status_then_succeeds() -> None:
    calls = 0
    delays: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(503, text="busy")
        return httpx.Response(200, text="ok")

    async def fake_sleep(delay: float) -> None:
        delays.append(delay)

    original_sleep = asyncio.sleep
    asyncio.sleep = fake_sleep
    try:

        async def main() -> str:
            http = make_client(handler, retries=2)
            try:
                return await http.get_text("https://example.test/")
            finally:
                await http.aclose()

        result = asyncio.run(main())
    finally:
        asyncio.sleep = original_sleep

    assert result == "ok"
    assert calls == 2
    assert delays == [0.5]


@pytest.mark.parametrize("status", sorted(RETRYABLE_STATUS))
def test_each_retryable_status_is_retried(status: int) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(status if calls == 1 else 200, text="ok")

    async def fake_sleep(delay: float) -> None:
        return None

    original_sleep = asyncio.sleep
    asyncio.sleep = fake_sleep
    try:

        async def main() -> str:
            http = make_client(handler, retries=1)
            try:
                return await http.get_text("https://example.test/")
            finally:
                await http.aclose()

        assert asyncio.run(main()) == "ok"
    finally:
        asyncio.sleep = original_sleep

    assert calls == 2


def test_does_not_retry_404() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(404, text="missing")

    async def main() -> None:
        http = make_client(handler, retries=2)
        try:
            await http.get_text("https://example.test/missing")
        finally:
            await http.aclose()

    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(main())
    assert calls == 1


def test_exhausts_retries_on_persistent_retryable_status() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(429, text="slow down")

    async def fake_sleep(delay: float) -> None:
        return None

    original_sleep = asyncio.sleep
    asyncio.sleep = fake_sleep
    try:

        async def main() -> None:
            http = make_client(handler, retries=2)
            try:
                await http.get_text("https://example.test/")
            finally:
                await http.aclose()

        with pytest.raises(httpx.HTTPStatusError):
            asyncio.run(main())
    finally:
        asyncio.sleep = original_sleep

    assert calls == 3  # initial try + 2 retries


def test_retries_transport_error() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectError("boom", request=request)
        return httpx.Response(200, text="recovered")

    async def fake_sleep(delay: float) -> None:
        return None

    original_sleep = asyncio.sleep
    asyncio.sleep = fake_sleep
    try:

        async def main() -> str:
            http = make_client(handler, retries=2)
            try:
                return await http.get_text("https://example.test/")
            finally:
                await http.aclose()

        assert asyncio.run(main()) == "recovered"
    finally:
        asyncio.sleep = original_sleep

    assert calls == 2


def test_missing_httpx_raises_missing_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "httpx", None)
    http = HttpClient()

    with pytest.raises(MissingDependency, match="pip install httpx"):
        http._get_client()
