"""Client for the NCLAT (National Company Law Appellate Tribunal) display board.

Portal: https://nclat.nic.in/display-board/judge

It is a Laravel app, so the flow is the classic Laravel one (docs/field-notes/nclat.md)::

    GET  /display-board/judge              -> session cookies + CSRF token in <input name="_token">
    POST /display-board/judgement_details  _token + search fields   -> HTML results table
    POST /display-board/view_order         _token + filing_no/order_date/order_type -> PDF

No captcha. A stale CSRF token earns HTTP 419 ("Page Expired"); the client then
reloads the page for a fresh token and retries once.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, timedelta
from types import TracebackType

import httpx

from govportal.errors import InputError, UnexpectedResponse
from govportal.http import PortalSession
from govportal.nclat.models import NCLATCase, OrderRef
from govportal.nclat.parser import find_csrf_token, parse_search_results, raise_for_json_error

BASE_URL = "https://nclat.nic.in/display-board"
SEARCH_PAGE = f"{BASE_URL}/judge"
SEARCH_URL = f"{BASE_URL}/judgement_details"
VIEW_ORDER_URL = f"{BASE_URL}/view_order"
LOCATIONS = ("delhi", "chennai")

#: Keep each query to one month: smaller answers, kinder to the server.
#: iter_judgments() walks longer ranges window by window.
MAX_WINDOW_DAYS = 31


def _portal_date(value: date) -> str:
    return value.strftime("%d-%m-%Y")


class NCLATClient:
    portal = "nclat"
    base_url = BASE_URL + "/"

    def __init__(self, session: PortalSession | None = None) -> None:
        self._http = session or PortalSession(self.base_url)
        self._token: str | None = None

    def __enter__(self) -> NCLATClient:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._http.close()

    def open(self) -> None:
        page = self._http.get(SEARCH_PAGE)
        token = find_csrf_token(page.text)
        if not token:
            raise UnexpectedResponse("no CSRF _token on the NCLAT search page")
        self._token = token

    def _post(self, url: str, fields: dict[str, str]) -> httpx.Response:
        if self._token is None:
            self.open()
        headers = {"Referer": SEARCH_PAGE, "X-Requested-With": "XMLHttpRequest"}
        response = self._http.post(
            url, data={"_token": self._token or "", **fields}, headers=headers
        )
        if response.status_code == 419:  # Laravel: CSRF token or session expired
            self.open()
            response = self._http.post(
                url, data={"_token": self._token or "", **fields}, headers=headers
            )
        if response.status_code >= 400:
            raise UnexpectedResponse(f"NCLAT answered HTTP {response.status_code} for {url}")
        return response

    def search_by_order_date(
        self, location: str, from_date: date, to_date: date
    ) -> list[NCLATCase]:
        location = location.strip().lower()
        if location not in LOCATIONS:
            raise InputError(f"location must be one of {', '.join(LOCATIONS)}")
        if from_date > to_date:
            raise InputError("from_date is after to_date")
        if (to_date - from_date).days >= MAX_WINDOW_DAYS:
            raise InputError(
                f"keep one query under {MAX_WINDOW_DAYS} days; "
                "use iter_judgments() for longer ranges"
            )
        # Every field the browser form posts, including the empty ones: the
        # server validates the full set.
        fields = {
            "search_by": "order_date_wise",
            "location": location,
            "case_type": "All",
            "category": "",
            "court": "",
            "case_year": "",
            "from_date": _portal_date(from_date),
            "to_date": _portal_date(to_date),
            "case_number": "",
            "text_name": "",
            "exact_search_word": "",
            "diary_no": "",
            "select_judge": "",
        }
        response = self._post(SEARCH_URL, fields)
        raise_for_json_error(response.text)
        return parse_search_results(response.text, location=location)

    def iter_judgments(self, location: str, from_date: date, to_date: date) -> Iterator[NCLATCase]:
        """Cases with at least one judgment in the range, fetched one window at a time."""
        start = from_date
        while start <= to_date:
            end = min(start + timedelta(days=MAX_WINDOW_DAYS - 1), to_date)
            for case in self.search_by_order_date(location, start, end):
                judgments = [o for o in case.orders if o.is_judgment]
                if judgments:
                    yield case.model_copy(update={"orders": judgments})
            start = end + timedelta(days=1)

    def download_order(self, ref: OrderRef, *, location: str) -> bytes:
        response = self._post(
            VIEW_ORDER_URL,
            {
                "search_type": "view_order",
                "bench_name": location.strip().lower(),
                "filing_no": ref.filing_no,
                "order_date": ref.order_date,
                "order_type": ref.order_type,
            },
        )
        is_pdf = (
            "pdf" in response.headers.get("content-type", "") or response.content[:5] == b"%PDF-"
        )
        if not is_pdf:
            raise UnexpectedResponse(
                f"expected a PDF for filing {ref.filing_no}, got something else"
            )
        return response.content
