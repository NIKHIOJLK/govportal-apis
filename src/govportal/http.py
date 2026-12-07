"""The HTTP layer every portal client sits on.

Government portals are slow, flaky and defensive, so this wrapper adds the four
things a plain ``httpx.Client`` does not:

1. **Browser-like headers.** Several portals reset the session or answer with a
   firewall page when the User-Agent looks like a script.
2. **Retries with exponential backoff and jitter** on timeouts, connection
   errors and 429/5xx answers.
3. **Politeness throttling.** At most one request per ``min_interval`` seconds
   per session, so we never hammer a public service.
4. **Block-page detection.** A WAF answers HTTP 200 with an HTML "Request
   Rejected" page; that must become an error, not be parsed as data.

It also exports and imports cookies, which is how a captcha session survives
between two stateless Lambda invocations (see :mod:`govportal.sealing`).
"""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import TracebackType
from typing import Any

import httpx

from govportal.errors import PortalBlocked, PortalUnavailable

log = logging.getLogger(__name__)

BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

DEFAULT_HEADERS: dict[str, str] = {
    "User-Agent": BROWSER_USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-IN,en;q=0.9",
}

#: Phrases that appear on firewall block pages instead of real content.
BLOCK_PAGE_MARKERS = ("Request Rejected", "The requested URL was rejected", "Access Denied")

Cookie = dict[str, str]


@dataclass(frozen=True)
class RetryPolicy:
    """How many times to try a request, and how long to wait in between."""

    attempts: int = 3
    backoff_base: float = 0.5
    backoff_cap: float = 4.0
    retry_on_status: frozenset[int] = field(
        default_factory=lambda: frozenset({429, 500, 502, 503, 504})
    )

    def delay(self, attempt: int) -> float:
        """Exponential backoff with "full jitter": a random wait in [0, base * 2^attempt].

        Jitter stops many clients that failed together from retrying together.
        """
        ceiling = min(self.backoff_cap, self.backoff_base * (2**attempt))
        return random.uniform(0, ceiling)


#: For requests that must not be repeated, such as a captcha submission:
#: a captcha is single-use, so a blind retry would only earn a rejection.
NO_RETRY = RetryPolicy(attempts=1)


def looks_blocked(response: httpx.Response) -> bool:
    """True when the response is a firewall/geo-block page rather than an answer."""
    if response.status_code == 403:
        return True
    content_type = response.headers.get("content-type", "")
    if "html" not in content_type:
        return False
    head = response.text[:800]
    return any(marker in head for marker in BLOCK_PAGE_MARKERS)


class PortalSession:
    """A cookie-keeping HTTP session with retries, throttling and block detection."""

    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 20.0,
        min_interval: float = 1.0,
        retry: RetryPolicy | None = None,
        headers: Mapping[str, str] | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._client = httpx.Client(
            base_url=base_url,
            headers={**DEFAULT_HEADERS, **(headers or {})},
            timeout=timeout,
            follow_redirects=True,
            transport=transport,
        )
        self._min_interval = min_interval
        self._retry = retry or RetryPolicy()
        self._sleep = sleep
        self._last_request_at: float | None = None

    # -- context manager -------------------------------------------------

    def __enter__(self) -> PortalSession:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    # -- requests --------------------------------------------------------

    def request(
        self, method: str, url: str, *, retry: RetryPolicy | None = None, **kwargs: Any
    ) -> httpx.Response:
        """Send a request, retrying transient failures.

        Raises:
            PortalBlocked: a firewall page came back (never retried: it will not clear).
            PortalUnavailable: every attempt failed with a network error or 429/5xx.
        """
        policy = retry or self._retry
        problem = "no attempt made"
        for attempt in range(policy.attempts):
            if attempt:
                self._sleep(policy.delay(attempt))
            self._throttle()
            try:
                response = self._client.request(method, url, **kwargs)
            except httpx.TransportError as exc:  # timeouts, DNS, refused, reset
                problem = f"{type(exc).__name__}: {exc}"
                log.warning(
                    "attempt %d/%d %s %s: %s", attempt + 1, policy.attempts, method, url, problem
                )
                continue

            if looks_blocked(response):
                raise PortalBlocked(
                    f"{response.url.host} answered with a block page "
                    f"(HTTP {response.status_code}). "
                    "Indian government portals often refuse non-Indian IPs: run from India "
                    "or deploy the Lambda in ap-south-1."
                )
            if response.status_code in policy.retry_on_status:
                problem = f"HTTP {response.status_code}"
                log.warning(
                    "attempt %d/%d %s %s: %s", attempt + 1, policy.attempts, method, url, problem
                )
                continue
            return response

        raise PortalUnavailable(
            f"{method} {url} failed after {policy.attempts} attempt(s): {problem}"
        )

    def get(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("POST", url, **kwargs)

    def _throttle(self) -> None:
        if self._last_request_at is not None:
            wait = self._min_interval - (time.monotonic() - self._last_request_at)
            if wait > 0:
                self._sleep(wait)
        self._last_request_at = time.monotonic()

    # -- cookies (for carrying a session across Lambda invocations) -------

    @property
    def cookies(self) -> httpx.Cookies:
        return self._client.cookies

    def export_cookies(self) -> list[Cookie]:
        return [
            {"name": c.name, "value": c.value or "", "domain": c.domain, "path": c.path}
            for c in self._client.cookies.jar
        ]

    def import_cookies(self, cookies: list[Cookie]) -> None:
        for c in cookies:
            self._client.cookies.set(
                c["name"], c["value"], domain=c.get("domain", ""), path=c.get("path", "/")
            )
