from __future__ import annotations

import httpx
import pytest
import respx

from govportal.errors import PortalBlocked, PortalUnavailable
from govportal.http import NO_RETRY, PortalSession, RetryPolicy, looks_blocked
from tests.conftest import fast_session

URL = "https://portal.example.gov.in/api"


@respx.mock
def test_retries_5xx_then_succeeds() -> None:
    route = respx.get(URL).mock(
        side_effect=[httpx.Response(503), httpx.Response(502), httpx.Response(200, text="ok")]
    )
    with fast_session("https://portal.example.gov.in") as s:
        assert s.get(URL).text == "ok"
    assert route.call_count == 3


@respx.mock
def test_gives_up_after_all_attempts() -> None:
    respx.get(URL).mock(side_effect=httpx.ConnectTimeout("slow"))
    with (
        fast_session("https://portal.example.gov.in", attempts=2) as s,
        pytest.raises(PortalUnavailable, match="after 2 attempt"),
    ):
        s.get(URL)


@respx.mock
def test_no_retry_policy_sends_once() -> None:
    route = respx.post(URL).mock(return_value=httpx.Response(503))
    with fast_session("https://portal.example.gov.in") as s, pytest.raises(PortalUnavailable):
        s.post(URL, retry=NO_RETRY)
    assert route.call_count == 1


@respx.mock
def test_waf_block_page_is_an_error_and_not_retried() -> None:
    page = "<html><title>Request Rejected</title>The requested URL was rejected.</html>"
    route = respx.get(URL).mock(
        return_value=httpx.Response(200, text=page, headers={"content-type": "text/html"})
    )
    with fast_session("https://portal.example.gov.in") as s, pytest.raises(PortalBlocked):
        s.get(URL)
    assert route.call_count == 1


def test_looks_blocked_ignores_normal_pages_and_binaries() -> None:
    request = httpx.Request("GET", URL)
    assert looks_blocked(httpx.Response(403, request=request))
    html = httpx.Response(200, text="<h1>Case Status</h1>", headers={"content-type": "text/html"})
    assert not looks_blocked(html)
    png = httpx.Response(
        200, content=b"\x89PNG Request Rejected", headers={"content-type": "image/png"}
    )
    assert not looks_blocked(png)


def test_backoff_is_bounded() -> None:
    policy = RetryPolicy(backoff_base=0.5, backoff_cap=2.0)
    assert all(0 <= policy.delay(n) <= 2.0 for n in range(10) for _ in range(20))


@respx.mock
def test_throttle_waits_between_requests() -> None:
    respx.get(URL).mock(return_value=httpx.Response(200))
    waits: list[float] = []
    with PortalSession("https://portal.example.gov.in", min_interval=5, sleep=waits.append) as s:
        s.get(URL)
        s.get(URL)
    assert len(waits) == 1
    assert 4 < waits[0] <= 5


@respx.mock
def test_cookies_survive_export_and_import() -> None:
    respx.get(URL).mock(
        return_value=httpx.Response(200, headers={"set-cookie": "SESSID=abc123; Path=/"})
    )
    with fast_session("https://portal.example.gov.in") as first:
        first.get(URL)
        exported = first.export_cookies()
    assert exported[0]["name"] == "SESSID"
    assert exported[0]["value"] == "abc123"

    seen = respx.get(f"{URL}/next").mock(return_value=httpx.Response(200))
    with fast_session("https://portal.example.gov.in") as second:
        second.import_cookies(exported)
        second.get(f"{URL}/next")
    assert seen.calls.last.request.headers["cookie"] == "SESSID=abc123"
