from __future__ import annotations

import json
from datetime import date

import httpx
import pytest
import respx

from govportal.errors import CaptchaRejected, InputError, NotFound, PortalError
from govportal.gst import GSTClient, decode_gstin, normalize_gstin
from govportal.gst import client as gst
from govportal.gst.gstin import check_character
from tests.conftest import fast_session, fixture_text

# --------------------------------------------------------------------------- GSTIN


@pytest.mark.parametrize(
    "gstin",
    [
        "27AAACR5055K1Z7",  # ordinary registration
        "33AAAGM0289C1DZ",  # TDS deductor (D at position 14)
        "27AAICA3918J1CT",  # TCS collector (C at position 14)
        "9917USA29016OS6",  # non-resident OIDAR layout
        "2317UNO00001UND",  # UN body / embassy (UIN)
    ],
)
def test_check_character_matches_real_layouts(gstin: str) -> None:
    assert check_character(gstin[:14]) == gstin[14]


def test_tutorial_example_fails_its_own_check_digit() -> None:
    # 27AAPFU0939F1Z5 is copied around many tutorials, but is not a valid GSTIN.
    with pytest.raises(InputError, match="check character"):
        normalize_gstin("27AAPFU0939F1Z5")


def test_decode() -> None:
    info = decode_gstin(" 07aabce1234f1z7 ")
    assert info.gstin == "07AABCE1234F1Z7"
    assert info.state == "Delhi"
    assert info.pan == "AABCE1234F"
    assert info.registration_number == "1"
    assert info.deductor_or_collector is None
    assert decode_gstin("33AAAGM0289C1DZ").deductor_or_collector == "TDS deductor"
    assert decode_gstin("2317UNO00001UND").pan is None


@pytest.mark.parametrize("bad", ["", "07AABCE1234F1Z", "AB AABCE1234F1Z7", "07AABCE1234F1Z#"])
def test_malformed_gstin(bad: str) -> None:
    with pytest.raises(InputError):
        normalize_gstin(bad)


# --------------------------------------------------------------------------- client


@pytest.fixture
def portal() -> respx.MockRouter:
    with respx.mock(assert_all_called=False) as mock:
        mock.get(gst.SEARCH_PAGE).mock(
            return_value=httpx.Response(
                200, text="<html></html>", headers={"set-cookie": "CaptchaCookie=c1; path=/"}
            )
        )
        mock.get(gst.CAPTCHA_URL).mock(
            return_value=httpx.Response(
                200, content=b"\x89PNG", headers={"content-type": "image/png"}
            )
        )
        yield mock


def test_taxpayer_lookup(portal: respx.MockRouter) -> None:
    route = portal.post(gst.TAXPAYER_URL).mock(
        return_value=httpx.Response(200, text=fixture_text("gst/taxpayer.json"))
    )
    with GSTClient(fast_session(gst.ORIGIN)) as client:
        client.fetch_captcha()
        state = client.export_state()
    with GSTClient.from_state(state, fast_session(gst.ORIGIN)) as client:
        taxpayer = client.taxpayer("07AABCE1234F1Z7", "123456")

    assert taxpayer.legal_name == "EXAMPLE TRADERS PRIVATE LIMITED"
    assert taxpayer.trade_name == "EXAMPLE TRADERS"
    assert taxpayer.is_active
    assert taxpayer.registration_date == date(2017, 7, 1)
    assert taxpayer.cancellation_date is None
    assert taxpayer.einvoice_enabled is True
    assert taxpayer.core_business_activity == "Service Provider and Others"
    assert taxpayer.principal_address is not None
    assert taxpayer.principal_address.pincode == "110001"
    assert "DEMO TOWER" in taxpayer.principal_address.one_line()
    assert taxpayer.extra["adhrVFlag"] == "No"  # unmapped fields are kept

    request = route.calls.last.request
    assert json.loads(request.content) == {"gstin": "07AABCE1234F1Z7", "captcha": "123456"}
    assert request.headers["origin"] == gst.ORIGIN
    assert request.headers["referer"] == gst.SEARCH_PAGE
    assert "CaptchaCookie=c1" in request.headers["cookie"]


@pytest.mark.parametrize(
    ("body", "error"),
    [
        ({"url": "/", "message": None, "errorCode": "SWEB_9000"}, CaptchaRejected),
        ({"error": {"errorCode": "RT-NPRFA-1008", "message": "No records"}}, PortalError),
        ({"status": 1}, NotFound),
    ],
)
def test_taxpayer_errors_arrive_inside_http_200(
    portal: respx.MockRouter, body: dict[str, object], error: type[Exception]
) -> None:
    route = portal.post(gst.TAXPAYER_URL).mock(return_value=httpx.Response(200, json=body))
    with GSTClient(fast_session(gst.ORIGIN)) as client:
        client.fetch_captcha()
        with pytest.raises(error):
            client.taxpayer("07AABCE1234F1Z7", "000000")
    assert route.call_count == 1  # a used captcha is never retried


def test_bad_gstin_never_reaches_the_portal(portal: respx.MockRouter) -> None:
    route = portal.post(gst.TAXPAYER_URL)
    with GSTClient(fast_session(gst.ORIGIN)) as client, pytest.raises(InputError):
        client.taxpayer("27AAPFU0939F1Z5", "123456")
    assert not route.called


def test_goods_and_services(portal: respx.MockRouter) -> None:
    route = portal.get(gst.GOODS_URL).mock(
        return_value=httpx.Response(200, text=fixture_text("gst/goodservice.json"))
    )
    with GSTClient(fast_session(gst.ORIGIN)) as client:
        items = client.goods_and_services("07AABCE1234F1Z7")
    assert [(i.code, i.kind) for i in items] == [
        ("998599", "service"),
        ("84713010", "goods"),
        ("85176290", "goods"),
    ]
    assert route.calls.last.request.url.params["gstin"] == "07AABCE1234F1Z7"


@respx.mock
def test_hsn_search_sends_the_category_the_portal_requires() -> None:
    route = respx.get(gst.HSN_URL).mock(
        return_value=httpx.Response(200, text=fixture_text("gst/hsn.json"))
    )
    with GSTClient(fast_session(gst.ORIGIN)) as client:
        codes = client.search_hsn("8471")
        client.search_hsn("software", by="description", goods=False)
    assert codes[0].code == "8471"
    first, second = (dict(c.request.url.params) for c in route.calls)
    assert first == {"inputText": "8471", "selectedType": "byCode", "category": "null"}
    assert second == {"inputText": "software", "selectedType": "byDesc", "category": "S"}
