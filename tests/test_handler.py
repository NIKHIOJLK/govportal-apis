from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
import respx

from govportal.api import handler
from govportal.ecourts import endpoints as ep
from govportal.sealing import SessionSealer
from tests.conftest import fast_session, fixture_text


@pytest.fixture(autouse=True)
def lambda_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("SESSION_KEY", SessionSealer.generate_key())
    monkeypatch.delenv("API_KEY", raising=False)
    monkeypatch.setattr(handler, "portal_session", fast_session)
    handler.sealer.cache_clear()
    handler.api_key.cache_clear()
    yield
    handler.sealer.cache_clear()
    handler.api_key.cache_clear()


def event(
    method: str,
    path: str,
    *,
    query: dict[str, str] | None = None,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    return {
        "version": "2.0",
        "rawPath": path,
        "queryStringParameters": query,
        "headers": headers or {},
        "requestContext": {"http": {"method": method}},
        "body": json.dumps(body) if body is not None else None,
        "isBase64Encoded": False,
    }


def call(evt: dict[str, Any]) -> tuple[int, Any]:
    result = handler.lambda_handler(evt, None)
    return result["statusCode"], json.loads(result["body"])


def test_health() -> None:
    assert call(event("GET", "/health")) == (200, {"status": "ok", "version": "0.1.0"})


def test_unknown_route_and_wrong_method() -> None:
    assert call(event("GET", "/nope"))[0] == 404
    assert call(event("DELETE", "/health"))[0] == 405


def test_api_key_is_enforced_when_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_KEY", "s3cret")
    assert call(event("GET", "/health"))[0] == 401
    assert call(event("GET", "/health", headers={"X-Api-Key": "wrong"}))[0] == 401
    assert call(event("GET", "/health", headers={"X-Api-Key": "s3cret"}))[0] == 200


def test_gst_validate_is_offline() -> None:
    status, body = call(event("GET", "/gst/validate", query={"gstin": "07AABCE1234F1Z7"}))
    assert status == 200
    assert body["state"] == "Delhi"
    status, body = call(event("GET", "/gst/validate", query={"gstin": "27AAPFU0939F1Z5"}))
    assert status == 400
    assert body["error"] == "invalid_input"


def test_missing_query_parameter() -> None:
    status, body = call(event("GET", "/gst/validate"))
    assert status == 400
    assert "gstin" in body["message"]


def test_bad_body_shapes() -> None:
    status, body = call(event("POST", "/ecourts/cnr", body={"cnr": "MHPU010012342024"}))
    assert status == 400
    assert {d["field"] for d in body["details"]} == {"captcha", "session_token"}
    raw = event("POST", "/ecourts/cnr")
    raw["body"] = "not json"
    assert call(raw)[0] == 400


def test_expired_or_forged_session_token() -> None:
    body = {"cnr": "MHPU010012342024", "captcha": "abc12", "session_token": "forged"}
    status, payload = call(event("POST", "/ecourts/cnr", body=body))
    assert status == 401
    assert payload["error"] == "session_expired"


def test_nclat_date_validation() -> None:
    status, body = call(
        event(
            "GET",
            "/nclat/judgments",
            query={"location": "delhi", "from": "1/11/2026", "to": "2026-11-30"},
        )
    )
    assert status == 400
    assert "from" in body["message"]


def test_captcha_flow_over_two_invocations() -> None:
    with respx.mock(assert_all_called=False) as mock:
        mock.get(ep.HOME_URL).mock(
            return_value=httpx.Response(
                200,
                text=fixture_text("ecourts/home.html"),
                headers={"set-cookie": "SERVICES_SESSID=s1; path=/"},
            )
        )
        mock.get(url__startswith=f"{ep.BASE_URL}/js/components.js").mock(
            return_value=httpx.Response(200, text=fixture_text("ecourts/components.js"))
        )
        mock.post(ep.HOME_URL, params={"p": ep.GET_CAPTCHA}).mock(
            return_value=httpx.Response(200, json={"status": 1, "app_token": "t1"})
        )
        mock.get(url__startswith=ep.CAPTCHA_IMAGE_URL).mock(
            return_value=httpx.Response(
                200, content=b"\x89PNG", headers={"content-type": "image/png"}
            )
        )
        search = mock.post(ep.HOME_URL, params={"p": ep.SEARCH_BY_CNR}).mock(
            return_value=httpx.Response(
                200,
                json={
                    "status": 1,
                    "app_token": "t2",
                    "casetype_list": fixture_text("ecourts/case_pending.html"),
                },
            )
        )

        status, challenge = call(event("POST", "/ecourts/cnr/captcha"))
        assert status == 200
        assert challenge["captcha_image"].startswith("data:image/png;base64,")
        assert challenge["expires_in"] == 300

        body = {
            "cnr": "MHPU010012342024",
            "captcha": "ab12c",
            "session_token": challenge["session_token"],
        }
        status, case = call(event("POST", "/ecourts/cnr", body=body))

    assert status == 200
    assert case["next_hearing_date"] == "2027-01-14"
    assert case["is_disposed"] is False
    sent = search.calls.last.request
    assert "SERVICES_SESSID=s1" in sent.headers["cookie"]
    assert b"app_token=t1" in sent.content


def test_portal_errors_map_to_http_status() -> None:
    with respx.mock(assert_all_called=False) as mock:
        mock.get(ep.HOME_URL).mock(return_value=httpx.Response(403, text="Forbidden"))
        status, body = call(event("GET", "/ecourts/states"))
    assert status == 503
    assert body["error"] == "portal_blocked"


def test_unexpected_exceptions_do_not_leak(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(_: handler.Request) -> None:
        raise RuntimeError("database password is hunter2")

    monkeypatch.setitem(handler.ROUTES, ("GET", "/health"), boom)
    status, body = call(event("GET", "/health"))
    assert status == 500
    assert "hunter2" not in json.dumps(body)
