from __future__ import annotations

import json
from datetime import date
from urllib.parse import parse_qs

import httpx
import pytest
import respx

from govportal.ecourts import ECourtsClient
from govportal.ecourts import endpoints as ep
from govportal.ecourts.parser import parse_case_detail, parse_envelope, parse_options
from govportal.errors import (
    CaptchaRejected,
    InputError,
    InvalidRequest,
    NotFound,
    UnexpectedResponse,
)
from tests.conftest import fast_session, fixture_text

# --------------------------------------------------------------------------- endpoints


def test_antibot_headers_resolved_from_components_js() -> None:
    headers = ep.parse_antibot_headers(fixture_text("ecourts/components.js"))
    assert headers == {"delimeter": "b64ttds7eew4", "Xgy786trbsd7y": "b64ttds7eew4"}


def test_antibot_headers_survive_renamed_variable_and_decoy() -> None:
    js = """
    function ajaxCall(o) {
        let k9 = 'zz11yy22';
        $.ajax({ headers: { abc: "xyz", "X-Guard": k9 } });
    }"""
    assert ep.parse_antibot_headers(js) == {"abc": "xyz", "X-Guard": "zz11yy22"}


def test_antibot_headers_ignore_blocks_without_a_secret() -> None:
    assert ep.parse_antibot_headers('$.ajax({headers: {"Accept": "application/pdf"}})') == {}


def test_components_js_url_keeps_cache_buster() -> None:
    url = ep.components_js_url(fixture_text("ecourts/home.html"))
    assert url == f"{ep.BASE_URL}/js/components.js?v=1765000000"
    assert ep.components_js_url("<html></html>") == ep.COMPONENTS_JS_FALLBACK


@pytest.mark.parametrize(
    "raw", ["MHPU010012342024", "mhpu-0100-1234-2024", " MHPU 0100 1234 2024 "]
)
def test_normalize_cnr(raw: str) -> None:
    assert ep.normalize_cnr(raw) == "MHPU010012342024"


@pytest.mark.parametrize("raw", ["", "MHPU01001234202", "1234010012342024", "MHPU01001234202X"])
def test_normalize_cnr_rejects_bad_input(raw: str) -> None:
    with pytest.raises(InputError):
        ep.normalize_cnr(raw)


def test_split_complex_value() -> None:
    assert ep.split_complex_value("1260008@5,6,7@N") == ("1260008", ["5", "6", "7"])
    assert ep.split_complex_value("1260008") == ("1260008", [])


# --------------------------------------------------------------------------- parser


def test_envelope_ok() -> None:
    assert parse_envelope('﻿{"status":1,"app_token":"t"}')["app_token"] == "t"


@pytest.mark.parametrize(
    ("body", "error"),
    [
        ('{"status":0,"errormsg":"Invalid Captcha...!"}', CaptchaRejected),
        ('{"errormsg":"<b>Oops!</b> Invalid Request...!"}', InvalidRequest),
        ("Oops! Invalid Request...! Try once again <a href='/'>Home</a>", InvalidRequest),
        ("Record not found#####", NotFound),
        ("", UnexpectedResponse),
        ("[1,2]", UnexpectedResponse),
    ],
)
def test_envelope_errors(body: str, error: type[Exception]) -> None:
    with pytest.raises(error):
        parse_envelope(body)


def test_status_zero_is_a_captcha_failure_only_after_sending_one() -> None:
    assert parse_envelope('{"status":0}')["status"] == 0
    with pytest.raises(CaptchaRejected):
        parse_envelope('{"status":0}', captcha_sent=True)


def test_parse_options_skips_placeholders() -> None:
    html = (
        '<option value="">Select district</option><option value="0">--</option>'
        '<option value="25">Pune</option>'
    )
    assert [(o.code, o.name) for o in parse_options(html)] == [("25", "Pune")]


def test_parse_pending_case() -> None:
    case = parse_case_detail(fixture_text("ecourts/case_pending.html"), cnr="MHPU010012342024")
    assert case.case_type == "RCS - REGULAR CIVIL SUIT"
    assert case.filing_number == "1234/2024"
    assert case.filing_date == date(2024, 3, 5)
    assert case.registration_date == date(2024, 3, 6)
    assert case.first_hearing_date == date(2024, 4, 12)
    assert case.next_hearing_date == date(2027, 1, 14)
    assert case.case_stage == "ISSUES"
    assert case.court == "4-CIVIL JUDGE SENIOR DIVISION"
    assert not case.is_disposed

    assert [(p.name, p.advocate) for p in case.petitioners] == [
        ("ASHA DEMO PATIL", "R K EXAMPLE"),
        ("VIJAY DEMO PATIL", "R K EXAMPLE"),
    ]
    # broken </br> markup runs entries together; "(3802)" must not split a name
    assert [(p.name, p.advocate) for p in case.respondents] == [
        ("DEMO HOUSING SOCIETY", "S M SAMPLE"),
        ("SECRETARY, DEMO HOUSING SOCIETY", None),
        ("M/S SAMPLE BUILDERS (3802)", "A N TESTER"),
        ("PUNE MUNICIPAL DEMO", None),
    ]
    assert case.acts[0].act == "CODE OF CIVIL PROCEDURE, 1908"
    assert case.acts[0].sections == [
        "9",
        "26",
    ]
    assert case.history[0].business_date == date(2026, 11, 18)
    assert case.history[0].hearing_date == date(2027, 1, 14)
    assert case.orders[0].url is None  # javascript link
    assert case.orders[1].url == "https://services.ecourts.gov.in/ecourtindia_v6/orders/demo2.pdf"


def test_parse_disposed_case() -> None:
    case = parse_case_detail(fixture_text("ecourts/case_disposed.html"), cnr="MHPU010000552019")
    assert case.is_disposed
    assert case.decision_date == date(2025, 8, 21)
    assert case.nature_of_disposal == "Contested--ACQUITTED"
    assert case.next_hearing_date is None
    assert case.respondents[0].advocate == "P Q DEMO"


def test_parse_case_not_found() -> None:
    with pytest.raises(NotFound):
        parse_case_detail("<span>This Case Code does not exists</span>", cnr="MHPU010012342024")
    with pytest.raises(NotFound):
        parse_case_detail("", cnr="MHPU010012342024")
    with pytest.raises(UnexpectedResponse):
        parse_case_detail("<div>Maintenance in progress</div>", cnr="MHPU010012342024")


# --------------------------------------------------------------------------- client (mocked portal)


def _envelope(token: str, **fields: object) -> httpx.Response:
    return httpx.Response(200, json={"status": 1, "app_token": token, **fields})


def _form(request: httpx.Request) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(request.content.decode(), keep_blank_values=True).items()}


@pytest.fixture
def portal() -> respx.MockRouter:
    with respx.mock(assert_all_called=False) as mock:
        mock.get(ep.HOME_URL).mock(
            return_value=httpx.Response(
                200,
                text=fixture_text("ecourts/home.html"),
                headers={
                    "set-cookie": "SERVICES_SESSID=sess42; path=/",
                    "content-type": "text/html",
                },
            )
        )
        mock.get(url__startswith=f"{ep.BASE_URL}/js/components.js").mock(
            return_value=httpx.Response(200, text=fixture_text("ecourts/components.js"))
        )
        mock.post(ep.HOME_URL, params={"p": ep.GET_CAPTCHA}, name="getCaptcha").mock(
            return_value=_envelope("tok1", div_captcha="<img>")
        )
        yield mock


def test_list_states_reads_home_dropdown(portal: respx.MockRouter) -> None:
    with ECourtsClient(fast_session(ep.HOME_URL)) as court:
        states = court.list_states()
    assert [s.name for s in states] == ["Maharashtra", "Bihar", "Delhi"]


def test_list_districts_sends_token_and_antibot_headers(portal: respx.MockRouter) -> None:
    route = portal.post(ep.HOME_URL, params={"p": ep.FILL_DISTRICT}).mock(
        return_value=_envelope("tok2", dist_list='<option value="25">Pune</option>')
    )
    with ECourtsClient(fast_session(ep.HOME_URL)) as court:
        districts = court.list_districts("1")
        assert court.app_token == "tok2"  # rotated from the response

    assert [(d.code, d.name) for d in districts] == [("25", "Pune")]
    request = route.calls.last.request
    assert _form(request) == {"state_code": "1", "ajax_req": "true", "app_token": "tok1"}
    assert request.headers["delimeter"] == "b64ttds7eew4"
    assert request.headers["xgy786trbsd7y"] == "b64ttds7eew4"
    assert request.headers["x-requested-with"] == "XMLHttpRequest"
    assert "SERVICES_SESSID=sess42" in request.headers["cookie"]


def test_rotated_antibot_secret_is_rescraped_and_request_replayed(portal: respx.MockRouter) -> None:
    fresh_js = fixture_text("ecourts/components.js").replace("b64ttds7eew4", "n3wS3cr3t")
    portal.get(url__startswith=f"{ep.BASE_URL}/js/components.js").mock(
        side_effect=[
            httpx.Response(200, text=fixture_text("ecourts/components.js")),
            httpx.Response(200, text=fresh_js),
        ]
    )
    route = portal.post(ep.HOME_URL, params={"p": ep.FILL_DISTRICT}).mock(
        side_effect=[
            httpx.Response(200, text="Oops! Invalid Request...!"),
            _envelope("tok3", dist_list='<option value="25">Pune</option>'),
        ]
    )
    with ECourtsClient(fast_session(ep.HOME_URL)) as court:
        assert court.list_districts("1")[0].name == "Pune"
    assert route.calls[0].request.headers["delimeter"] == "b64ttds7eew4"
    assert route.calls[1].request.headers["delimeter"] == "n3wS3cr3t"


def test_rotation_found_via_a_newer_components_build(portal: respx.MockRouter) -> None:
    """The old build URL still serves the old secret; the reloaded home page links a new one."""
    newer_home = fixture_text("ecourts/home.html").replace("v=1765000000", "v=1765003600")
    portal.get(ep.HOME_URL).mock(
        side_effect=[
            httpx.Response(200, text=fixture_text("ecourts/home.html")),
            httpx.Response(200, text=newer_home),
        ]
    )
    old_js = fixture_text("ecourts/components.js")
    new_js = old_js.replace("b64ttds7eew4", "n3wBu1ld")

    def serve_js(request: httpx.Request) -> httpx.Response:
        newer = request.url.params.get("v") == "1765003600"
        return httpx.Response(200, text=new_js if newer else old_js)

    portal.get(url__startswith=f"{ep.BASE_URL}/js/components.js").mock(side_effect=serve_js)
    route = portal.post(ep.HOME_URL, params={"p": ep.FILL_DISTRICT}).mock(
        side_effect=[
            httpx.Response(200, text="Oops! Invalid Request...!"),
            _envelope("tok3", dist_list='<option value="25">Pune</option>'),
        ]
    )
    with ECourtsClient(fast_session(ep.HOME_URL)) as court:
        court.list_districts("1")
    assert route.calls[1].request.headers["delimeter"] == "n3wBu1ld"


def test_invalid_request_without_rotation_is_raised(portal: respx.MockRouter) -> None:
    portal.post(ep.HOME_URL, params={"p": ep.FILL_DISTRICT}).mock(
        return_value=httpx.Response(200, text="Oops! Invalid Request...!")
    )
    with ECourtsClient(fast_session(ep.HOME_URL)) as court, pytest.raises(InvalidRequest):
        court.list_districts("1")


def test_list_complexes_fills_district_first(portal: respx.MockRouter) -> None:
    district = portal.post(ep.HOME_URL, params={"p": ep.FILL_DISTRICT}).mock(
        return_value=_envelope("tok2", dist_list="")
    )
    portal.post(ep.HOME_URL, params={"p": ep.FILL_COMPLEX}).mock(
        return_value=_envelope(
            "tok3", complex_list='<option value="1010025@2,3@N">Pune District Court</option>'
        )
    )
    with ECourtsClient(fast_session(ep.HOME_URL)) as court:
        complexes = court.list_complexes("1", "25")
    assert district.called
    assert complexes[0].code == "1010025"
    assert complexes[0].establishment_codes == ["2", "3"]


def test_cnr_lookup_across_two_invocations(portal: respx.MockRouter) -> None:
    """Invocation 1 fetches the captcha; invocation 2 rebuilds the session and searches."""
    portal.get(url__startswith=ep.CAPTCHA_IMAGE_URL).mock(
        return_value=httpx.Response(200, content=b"\x89PNG", headers={"content-type": "image/png"})
    )
    search = portal.post(ep.HOME_URL, params={"p": ep.SEARCH_BY_CNR}).mock(
        return_value=_envelope("tok9", casetype_list=fixture_text("ecourts/case_pending.html"))
    )

    with ECourtsClient(fast_session(ep.HOME_URL)) as first:
        captcha = first.fetch_captcha()
        state = json.loads(json.dumps(first.export_state()))  # must be JSON-serialisable
    assert captcha.media_type == "image/png"

    with ECourtsClient.from_state(state, fast_session(ep.HOME_URL)) as second:
        case = second.case_by_cnr("mhpu-0100-1234-2024", " ab12c ")

    assert case.next_hearing_date == date(2027, 1, 14)
    request = search.calls.last.request
    assert _form(request) == {
        "cino": "MHPU010012342024",
        "fcaptcha_code": "ab12c",
        "ajax_req": "true",
        "app_token": "tok1",
    }
    assert "SERVICES_SESSID=sess42" in request.headers["cookie"]
    assert request.headers["delimeter"] == "b64ttds7eew4"


def test_wrong_captcha_is_reported_and_not_retried(portal: respx.MockRouter) -> None:
    search = portal.post(ep.HOME_URL, params={"p": ep.SEARCH_BY_CNR}).mock(
        return_value=httpx.Response(
            200, json={"status": 0, "app_token": "t", "errormsg": "Invalid Captcha"}
        )
    )
    client = ECourtsClient.from_state(
        {"cookies": [], "app_token": "t0", "antibot_headers": {}}, fast_session(ep.HOME_URL)
    )
    with client, pytest.raises(CaptchaRejected):
        client.case_by_cnr("MHPU010012342024", "wrong")
    assert search.call_count == 1


def test_captcha_endpoint_must_return_an_image(portal: respx.MockRouter) -> None:
    portal.get(url__startswith=ep.CAPTCHA_IMAGE_URL).mock(
        return_value=httpx.Response(
            200, text="<html>error</html>", headers={"content-type": "text/html"}
        )
    )
    with ECourtsClient(fast_session(ep.HOME_URL)) as court, pytest.raises(UnexpectedResponse):
        court.fetch_captcha()


def test_cnr_lookup_needs_a_captcha_session() -> None:
    with ECourtsClient(fast_session(ep.HOME_URL)) as court, pytest.raises(InputError):
        court.case_by_cnr("MHPU010012342024", "abc12")
