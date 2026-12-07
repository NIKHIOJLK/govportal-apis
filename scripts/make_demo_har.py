"""Build examples/ecourts-cnr-demo.har: a small, SYNTHETIC capture of an eCourts CNR lookup.

It follows the real request chain (home page -> components.js -> getCaptcha ->
fillDistrict -> captcha image -> searchByCNR, with one wrong captcha), but every
cookie, token, secret, CNR and party name in it is made up. It exists so that
`govportal har analyze` can be tried, and tested, without a live capture.

To map the live portal, record your own capture instead (see README).

    python scripts/make_demo_har.py
"""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

BASE = "https://services.ecourts.gov.in/ecourtindia_v6"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
SESSION = "demo0sess1on2cookie3value4"
SECRET = "q8Zx2kLm9Tr4"  # noqa: S105 - fake anti-bot secret for the demo
TOKENS = ["", "a1f9c2e47b3d8e6f", "b27c4d1e9f0a3b5c", "c3d05e8f1a2b4c6d", "d48e6f9a0b1c2d3e"]
CNR = "MHPU010012342024"

HOME_HTML = """<!DOCTYPE html><html><head><title>eCourts Services</title>
<script src="/ecourtindia_v6/js/components.js?v=1765000000"></script></head><body>
<select id="sess_state_code" name="sess_state_code"><option value="0">Select state</option>
<option value="1">Maharashtra</option><option value="8">Bihar</option></select>
</body></html>"""

COMPONENTS_JS = f"""
function ajaxCall(jsonobj)
{{
    var delimeter="{SECRET}";
    var settings = {{
        url: jsonobj.url,
        type: "POST",
        data: jsonobj.data + "&ajax_req=true&app_token=" + $("#app_token").val(),
        headers: {{
            "delimeter": delimeter,
            "Xgy786trbsd7y": delimeter
        }},
    }};
    return $.ajax(settings);
}}
"""

CASE_HTML = """<h2>Case Details</h2><table class="table case_details_table">
<tr><th>Case Type</th><td>RCS - REGULAR CIVIL SUIT</td></tr>
<tr><th>CNR Number</th><td>MHPU010012342024</td></tr></table>
<h3>Case Status</h3><table class="table case_status_table">
<tr><th>Next Hearing Date</th><td>14th January 2027</td></tr></table>"""

PNG_1PX = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGD4DwABBAEAwS2OUAAAAABJRU5ErkJggg=="
)

_clock = datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC)


def _entry(
    method: str,
    url: str,
    *,
    resource: str,
    mime: str,
    body: str | bytes = "",
    status: int = 200,
    form: dict[str, str] | None = None,
    extra_headers: dict[str, str] | None = None,
    set_cookie: tuple[str, str] | None = None,
    send_cookie: bool = True,
) -> dict[str, Any]:
    global _clock
    _clock += timedelta(milliseconds=700)
    headers = [
        {"name": "User-Agent", "value": UA},
        {"name": "Accept-Language", "value": "en-IN,en;q=0.9"},
    ]
    if send_cookie:
        headers.append({"name": "Cookie", "value": f"SERVICES_SESSID={SESSION}"})
    for name, value in (extra_headers or {}).items():
        headers.append({"name": name, "value": value})
    request: dict[str, Any] = {
        "method": method,
        "url": url,
        "httpVersion": "HTTP/1.1",
        "headers": headers,
        "cookies": [{"name": "SERVICES_SESSID", "value": SESSION}] if send_cookie else [],
        "queryString": [],
        "headersSize": -1,
        "bodySize": -1,
    }
    if form is not None:
        text = urlencode(form)
        request["postData"] = {
            "mimeType": "application/x-www-form-urlencoded; charset=UTF-8",
            "text": text,
            "params": [{"name": k, "value": v} for k, v in form.items()],
        }
    if isinstance(body, bytes):
        content = {
            "size": len(body),
            "mimeType": mime,
            "text": base64.b64encode(body).decode(),
            "encoding": "base64",
        }
    else:
        content = {"size": len(body), "mimeType": mime, "text": body}
    response: dict[str, Any] = {
        "status": status,
        "statusText": "OK",
        "httpVersion": "HTTP/1.1",
        "headers": [{"name": "Content-Type", "value": mime}],
        "cookies": [],
        "content": content,
        "redirectURL": "",
        "headersSize": -1,
        "bodySize": -1,
    }
    if set_cookie:
        response["headers"].append(
            {"name": "Set-Cookie", "value": f"{set_cookie[0]}={set_cookie[1]}; path=/; HttpOnly"}
        )
        response["cookies"] = [{"name": set_cookie[0], "value": set_cookie[1]}]
    return {
        "startedDateTime": _clock.isoformat().replace("+00:00", "Z"),
        "time": 120,
        "_resourceType": resource,
        "request": request,
        "response": response,
        "cache": {},
        "timings": {"send": 1, "wait": 100, "receive": 19},
    }


def _ajax(
    action: str, token_in: str, token_out: str, fields: dict[str, str], reply: dict[str, Any]
) -> dict[str, Any]:
    return _entry(
        "POST",
        f"{BASE}/?p={action}",
        resource="xhr",
        mime="application/json",
        form={**fields, "ajax_req": "true", "app_token": token_in},
        extra_headers={
            "X-Requested-With": "XMLHttpRequest",
            "Origin": "https://services.ecourts.gov.in",
            "Referer": f"{BASE}/",
            "delimeter": SECRET,
            "Xgy786trbsd7y": SECRET,
        },
        body=json.dumps({**reply, "app_token": token_out}),
    )


def build() -> dict[str, Any]:
    entries = [
        _entry(
            "GET",
            f"{BASE}/",
            resource="document",
            mime="text/html",
            body=HOME_HTML,
            set_cookie=("SERVICES_SESSID", SESSION),
            send_cookie=False,
        ),
        _entry(
            "GET",
            f"{BASE}/css/bootstrap.min.css",
            resource="stylesheet",
            mime="text/css",
            body="body{}",
        ),
        _entry(
            "GET",
            "https://www.googletagmanager.com/gtag/js?id=G-DEMO",
            resource="script",
            mime="application/javascript",
            body="/* analytics */",
            send_cookie=False,
        ),
        _entry(
            "GET",
            f"{BASE}/js/components.js?v=1765000000",
            resource="script",
            mime="application/javascript",
            body=COMPONENTS_JS,
        ),
        _ajax(
            "casestatus/getCaptcha",
            TOKENS[0],
            TOKENS[1],
            {},
            {
                "status": 1,
                "div_captcha": "<img id='captcha_image' "
                "src='vendor/securimage/securimage_show.php'>",
            },
        ),
        _ajax(
            "casestatus/fillDistrict",
            TOKENS[1],
            TOKENS[2],
            {"state_code": "1"},
            {"status": 1, "dist_list": "<option value='25'>Pune</option>"},
        ),
        _entry(
            "GET",
            f"{BASE}/vendor/securimage/securimage_show.php?0.73164",
            resource="image",
            mime="image/png",
            body=PNG_1PX,
        ),
        _ajax(
            "cnr_status/searchByCNR",
            TOKENS[2],
            TOKENS[3],
            {"cino": CNR, "fcaptcha_code": "x7k2p"},
            {"status": 0, "errormsg": "Invalid Captcha...!"},
        ),
        _entry(
            "GET",
            f"{BASE}/vendor/securimage/securimage_show.php?0.22190",
            resource="image",
            mime="image/png",
            body=PNG_1PX,
        ),
        _ajax(
            "cnr_status/searchByCNR",
            TOKENS[3],
            TOKENS[4],
            {"cino": CNR, "fcaptcha_code": "m4q8z"},
            {"status": 1, "casetype_list": CASE_HTML},
        ),
    ]
    return {
        "log": {
            "version": "1.2",
            "creator": {"name": "govportal synthetic demo", "version": "1"},
            "entries": entries,
        }
    }


if __name__ == "__main__":
    out = Path(__file__).resolve().parents[1] / "examples" / "ecourts-cnr-demo.har"
    out.write_text(json.dumps(build(), indent=1) + "\n", encoding="utf-8")
    print(f"wrote {out}")
