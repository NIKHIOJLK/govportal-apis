from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import pytest

from govportal.har import analyze, load_har, to_json, to_markdown
from govportal.har.analyze import ApiMap, is_cache_buster, route_of, template_path
from govportal.har.report import mask

DEMO = Path(__file__).parents[1] / "examples" / "ecourts-cnr-demo.har"


@pytest.fixture(scope="module")
def demo() -> ApiMap:
    return analyze(load_har(DEMO))


def _endpoint(api: ApiMap, fragment: str) -> Any:
    return next(e for e in api.endpoints if fragment in e.label)


def test_static_files_and_analytics_are_dropped(demo: ApiMap) -> None:
    labels = [e.label for e in demo.endpoints]
    assert labels == [
        "POST /ecourtindia_v6/?p=casestatus/getCaptcha",
        "POST /ecourtindia_v6/?p=casestatus/fillDistrict",
        "GET /ecourtindia_v6/vendor/securimage/securimage_show.php",
        "POST /ecourtindia_v6/?p=cnr_status/searchByCNR",
    ]


def test_rotating_token_is_detected_across_endpoints(demo: ApiMap) -> None:
    search = _endpoint(demo, "searchByCNR")
    token = search.fields[("form", "app_token")]
    assert token.is_rotating
    assert token.varies
    assert [s.where for s in token.sources if s] == ["$.app_token", "$.app_token"]
    assert any("rotating token" in f and "app_token" in f for f in demo.findings)


def test_antibot_header_traced_to_javascript(demo: ApiMap) -> None:
    header = _endpoint(demo, "fillDistrict").fields[("header", "delimeter")]
    source = header.sources[0]
    assert source is not None
    assert source.kind == "body"
    assert demo.exchanges[source.exchange].path.endswith("components.js")
    assert source.where.endswith('var delimeter="')
    assert any("Custom header `delimeter`" in f and "JavaScript" in f for f in demo.findings)


def test_captcha_gate_and_session_cookie(demo: ApiMap) -> None:
    captcha_image = _endpoint(demo, "securimage")
    assert captcha_image.kind == "captcha"
    assert captcha_image.cache_busted
    search = _endpoint(demo, "searchByCNR")
    assert [f.name for f in search.captcha_fields] == ["fcaptcha_code"]
    assert search.fields[("form", "fcaptcha_code")].sources == [None, None]  # never traced
    assert [(c.name, c.set_by) for c in demo.cookies] == [("SERVICES_SESSID", [1])]


def test_chain_lists_providers_before_consumers(demo: ApiMap) -> None:
    order = [step.exchange for step in demo.chain]
    assert order == sorted(order)
    first = demo.chain[0]
    assert first.exchange == 1
    assert "cookie `SERVICES_SESSID`" in first.provides
    script = next(s for s in demo.chain if "components.js" in s.label)
    assert "`delimeter`" in script.provides


def test_markdown_masks_values_by_default(demo: ApiMap) -> None:
    masked = to_markdown(demo, title="demo")
    assert "q8Zx2kLm9Tr4" not in masked
    assert "q8Zx… (12 chars)" in masked
    assert "## Request chain" in masked
    assert "## Findings" in masked
    assert "q8Zx2kLm9Tr4" in to_markdown(demo, show_values=True)


def test_json_report_is_serialisable(demo: ApiMap) -> None:
    data = json.loads(json.dumps(to_json(demo)))
    assert data["requests"] == 10
    assert len(data["endpoints"]) == 4
    assert data["cookies"] == [{"name": "SERVICES_SESSID", "set_by": [1], "sent_with": 8}]


def _har(*entries: dict[str, Any]) -> dict[str, Any]:
    return {"log": {"entries": list(entries)}}


def _entry(url: str, *, method: str = "GET", when: str, **extra: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "startedDateTime": when,
        "request": {"method": method, "url": url, "headers": [], "cookies": []},
        "response": {"status": 200, "headers": [], "cookies": [], "content": {}},
    }
    for key, value in extra.items():
        section, field = key.split("__")
        entry[section][field] = value
    return entry


def test_entries_are_sorted_by_time_and_bodies_decoded() -> None:
    body = base64.b64encode(json.dumps({"token": "tok_9d8f7e6c5b"}).encode()).decode()
    exchanges = load_har(
        _har(
            _entry("https://x.gov.in/api/b", when="2026-12-07T10:00:02Z"),
            _entry(
                "https://x.gov.in/api/a",
                when="2026-12-07T10:00:01Z",
                response__content={
                    "mimeType": "application/json",
                    "text": body,
                    "encoding": "base64",
                },
                response__headers=[{"name": "Set-Cookie", "value": "SID=s3ss10n; Path=/"}],
            ),
        )
    )
    assert [e.path for e in exchanges] == ["/api/a", "/api/b"]
    assert exchanges[0].json_response == {"token": "tok_9d8f7e6c5b"}
    assert exchanges[0].set_cookies == [("SID", "s3ss10n")]  # parsed from the raw header


def test_json_request_bodies_are_traced() -> None:
    api = analyze(
        load_har(
            _har(
                _entry(
                    "https://x.gov.in/session",
                    method="POST",
                    when="2026-12-07T10:00:01Z",
                    response__content={
                        "mimeType": "application/json",
                        "text": '{"data":{"key":"k3y-1234abcd"}}',
                    },
                ),
                _entry(
                    "https://x.gov.in/search",
                    method="POST",
                    when="2026-12-07T10:00:02Z",
                    request__postData={
                        "mimeType": "application/json",
                        "text": '{"auth":{"key":"k3y-1234abcd"}}',
                    },
                ),
            )
        )
    )
    use = api.endpoints[1].fields[("json", "auth.key")]
    assert use.sources[0] is not None
    assert use.sources[0].where == "$.data.key"


def test_helpers() -> None:
    assert is_cache_buster("0.73164", "")
    assert is_cache_buster("_", "1712345678")
    assert not is_cache_buster("state_code", "1")
    assert (
        template_path("/api/cases/12345/orders/9f8e7d6c5b4a39281706")
        == "/api/cases/{id}/orders/{id}"
    )
    assert mask("short") == "short"
    assert mask("abcdefghij") == "abcd… (10 chars)"


def test_route_detection_needs_a_path_like_value() -> None:
    exchanges = load_har(
        _har(
            _entry(
                "https://x.gov.in/?p=casestatus/fillDistrict&lang=en", when="2026-12-07T10:00:00Z"
            )
        )
    )
    assert route_of(exchanges[0]) == "p=casestatus/fillDistrict"


def test_not_a_har_file() -> None:
    with pytest.raises(ValueError, match=r"log\.entries"):
        load_har({"hello": "world"})
