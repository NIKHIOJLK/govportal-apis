from __future__ import annotations

from datetime import date
from urllib.parse import parse_qs

import httpx
import pytest
import respx

from govportal.errors import InputError, PortalError, UnexpectedResponse
from govportal.nclat import NCLATClient, OrderRef
from govportal.nclat import client as nclat
from govportal.nclat.parser import find_csrf_token, parse_search_results
from tests.conftest import fast_session, fixture_text


def _form(request: httpx.Request) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(request.content.decode(), keep_blank_values=True).items()}


def test_csrf_token_prefers_the_form_input() -> None:
    assert find_csrf_token(fixture_text("nclat/search_page.html")) == "csrfInputToken9876543210"
    assert find_csrf_token('<meta name="csrf-token" content="m1">') == "m1"
    assert find_csrf_token("<html></html>") is None


def test_parse_results() -> None:
    cases = parse_search_results(fixture_text("nclat/results.html"), location="delhi")
    assert len(cases) == 2
    first = cases[0]
    assert first.filing_no == "9910110001232026"
    assert first.case_number == "Company Appeal (AT) (Insolvency) No. 101 of 2026"
    assert (first.petitioner, first.respondent) == ("DEMO STEEL LIMITED", "SAMPLE BANK LIMITED")
    assert [(o.order_date, o.order_type, o.is_judgment) for o in first.orders] == [
        ("2026-11-12", "J", True),
        ("2026-11-03", "O", False),
    ]
    assert first.latest_order_date == date(2026, 11, 12)
    assert cases[1].respondent == "COMPETITION COMMISSION OF INDIA"


@pytest.fixture
def portal() -> respx.MockRouter:
    with respx.mock(assert_all_called=False) as mock:
        mock.get(nclat.SEARCH_PAGE).mock(
            return_value=httpx.Response(200, text=fixture_text("nclat/search_page.html"))
        )
        yield mock


def test_search_posts_full_form_with_csrf_token(portal: respx.MockRouter) -> None:
    route = portal.post(nclat.SEARCH_URL).mock(
        return_value=httpx.Response(200, text=fixture_text("nclat/results.html"))
    )
    with NCLATClient(fast_session(nclat.BASE_URL)) as client:
        cases = client.search_by_order_date("Delhi", date(2026, 11, 1), date(2026, 11, 30))
    assert len(cases) == 2
    form = _form(route.calls.last.request)
    assert form["_token"] == "csrfInputToken9876543210"
    assert form["from_date"] == "01-11-2026"
    assert form["to_date"] == "30-11-2026"
    assert form["search_by"] == "order_date_wise"
    assert form["location"] == "delhi"
    assert form["diary_no"] == ""  # empty fields are still sent


def test_expired_csrf_token_is_refreshed_once(portal: respx.MockRouter) -> None:
    page = portal.get(nclat.SEARCH_PAGE)
    page.mock(
        side_effect=[
            httpx.Response(200, text='<input name="_token" value="old">'),
            httpx.Response(200, text='<input name="_token" value="new">'),
        ]
    )
    route = portal.post(nclat.SEARCH_URL).mock(
        side_effect=[
            httpx.Response(419, text="Page Expired"),
            httpx.Response(200, text=fixture_text("nclat/results.html")),
        ]
    )
    with NCLATClient(fast_session(nclat.BASE_URL)) as client:
        client.search_by_order_date("delhi", date(2026, 11, 1), date(2026, 11, 2))
    assert [_form(c.request)["_token"] for c in route.calls] == ["old", "new"]


def test_validation_error_json(portal: respx.MockRouter) -> None:
    portal.post(nclat.SEARCH_URL).mock(
        return_value=httpx.Response(
            200, json={"status": False, "errors": {"from_date": ["required"]}}
        )
    )
    with (
        NCLATClient(fast_session(nclat.BASE_URL)) as client,
        pytest.raises(PortalError, match="from_date"),
    ):
        client.search_by_order_date("delhi", date(2026, 11, 1), date(2026, 11, 2))


@pytest.mark.parametrize(
    ("location", "start", "end"),
    [
        ("mumbai", date(2026, 11, 1), date(2026, 11, 2)),
        ("delhi", date(2026, 11, 5), date(2026, 11, 1)),
        ("delhi", date(2026, 1, 1), date(2026, 3, 1)),
    ],
)
def test_search_input_checks(location: str, start: date, end: date) -> None:
    with NCLATClient(fast_session(nclat.BASE_URL)) as client, pytest.raises(InputError):
        client.search_by_order_date(location, start, end)


def test_iter_judgments_walks_month_windows_and_keeps_judgments(portal: respx.MockRouter) -> None:
    route = portal.post(nclat.SEARCH_URL).mock(
        return_value=httpx.Response(200, text=fixture_text("nclat/results.html"))
    )
    with NCLATClient(fast_session(nclat.BASE_URL)) as client:
        cases = list(client.iter_judgments("delhi", date(2026, 9, 1), date(2026, 11, 30)))
    windows = [(_form(c.request)["from_date"], _form(c.request)["to_date"]) for c in route.calls]
    assert windows == [
        ("01-09-2026", "01-10-2026"),
        ("02-10-2026", "01-11-2026"),
        ("02-11-2026", "30-11-2026"),
    ]
    # case 2 only has a daily order; case 1 keeps only its judgment
    assert {c.filing_no for c in cases} == {"9910110001232026"}
    assert all(o.is_judgment for c in cases for o in c.orders)


def test_download_order_returns_pdf_bytes(portal: respx.MockRouter) -> None:
    route = portal.post(nclat.VIEW_ORDER_URL).mock(
        return_value=httpx.Response(
            200, content=b"%PDF-1.7 demo", headers={"content-type": "application/pdf"}
        )
    )
    ref = OrderRef(filing_no="9910110001232026", order_date="2026-11-12", order_type="J")
    with NCLATClient(fast_session(nclat.BASE_URL)) as client:
        assert client.download_order(ref, location="delhi").startswith(b"%PDF")
    assert _form(route.calls.last.request)["bench_name"] == "delhi"


def test_download_order_rejects_html(portal: respx.MockRouter) -> None:
    portal.post(nclat.VIEW_ORDER_URL).mock(
        return_value=httpx.Response(
            200, text="<html>No file</html>", headers={"content-type": "text/html"}
        )
    )
    ref = OrderRef(filing_no="1", order_date="2026-11-12", order_type="J")
    with NCLATClient(fast_session(nclat.BASE_URL)) as client, pytest.raises(UnexpectedResponse):
        client.download_order(ref, location="delhi")
