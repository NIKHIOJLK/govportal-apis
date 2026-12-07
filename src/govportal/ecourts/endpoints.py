"""What the eCourts district-court portal expects on the wire.

Portal: https://services.ecourts.gov.in/ecourtindia_v6/

How the private API works (see docs/field-notes/ecourts.md for how it was mapped):

* Every data call is an AJAX ``POST`` to ``/ecourtindia_v6/?p=<controller>/<action>``
  with a form body that always carries ``ajax_req=true`` and ``app_token``.
* ``app_token`` **rotates**: every JSON response returns the token the *next*
  request must send.
* Every AJAX call must also carry anti-bot headers. Their names and the secret
  value are written into ``js/components.js`` (inside ``ajaxCall()``), and the
  portal republishes that file with a new secret roughly every hour. So they are
  scraped per session, never hard-coded.
* Searches are captcha-gated with a Securimage captcha tied to the
  ``SERVICES_SESSID`` cookie.
"""

from __future__ import annotations

import re

from govportal.errors import InputError

BASE_URL = "https://services.ecourts.gov.in/ecourtindia_v6"
HOME_URL = f"{BASE_URL}/"
ORIGIN = "https://services.ecourts.gov.in"
CAPTCHA_IMAGE_URL = f"{BASE_URL}/vendor/securimage/securimage_show.php"
COMPONENTS_JS_FALLBACK = f"{BASE_URL}/js/components.js"

# controller/action names, as the portal's own JavaScript calls them
GET_CAPTCHA = "casestatus/getCaptcha"  # hands out the first app_token
FILL_DISTRICT = "casestatus/fillDistrict"
FILL_COMPLEX = "casestatus/fillcomplex"
SEARCH_BY_CNR = "cnr_status/searchByCNR"


def ajax_url(action: str) -> str:
    return f"{BASE_URL}/?p={action}"


# --- anti-bot headers -----------------------------------------------------

#: The home page links components.js with a cache-buster: js/components.js?v=1784899796
_COMPONENTS_JS_RE = re.compile(r"js/components\.js(?:\?v=[\w.]+)?")

#: A ``headers: { ... }`` object literal inside the jQuery $.ajax call.
_HEADERS_BLOCK_RE = re.compile(r"headers\s*:\s*\{([^{}]*)\}")

#: One entry of that object: "name": "literal"  or  "name": someVariable
_HEADER_ENTRY_RE = re.compile(
    r"""["']?([A-Za-z0-9_-]+)["']?\s*:\s*(?:["']([^"']*)["']|([A-Za-z_$][\w$]*))"""
)


def components_js_url(home_html: str) -> str:
    """URL of the exact components.js build the home page references."""
    match = _COMPONENTS_JS_RE.search(home_html or "")
    return f"{BASE_URL}/{match.group(0)}" if match else COMPONENTS_JS_FALLBACK


def _resolve_js_string(js: str, variable: str) -> str | None:
    """Value of ``var <variable> = "..."`` (or let/const) in a JS source."""
    pattern = rf"""(?:var|let|const)\s+{re.escape(variable)}\s*=\s*["']([^"']+)["']"""
    match = re.search(pattern, js)
    return match.group(1) if match else None


def parse_antibot_headers(js: str) -> dict[str, str]:
    """Extract the headers ``ajaxCall()`` adds to every request.

    The block looks like::

        var delimeter="b64ttds7eew4";
        ...
        headers: { "delimeter": delimeter, "Xgy786trbsd7y": delimeter },

    Header *names* have changed before, and so has the decoy header, so nothing
    is pinned: we take the first ``headers`` block that references a JS
    variable, resolve every variable to its string value, and send exactly that.
    Returns ``{}`` if no such block exists (the portal changed again).
    """
    for block in _HEADERS_BLOCK_RE.findall(js):
        headers: dict[str, str] = {}
        uses_variable = False
        for name, literal, variable in _HEADER_ENTRY_RE.findall(block):
            if variable:
                value = _resolve_js_string(js, variable)
                if value is None:
                    continue
                uses_variable = True
                headers[name] = value
            else:
                headers[name] = literal
        if uses_variable:
            return headers
    return {}


# --- input validation -----------------------------------------------------

#: CNR = 4-letter court code (state + district), 8-character establishment/serial,
#: 4-digit year. Example: MHAU019999992015.
_CNR_RE = re.compile(r"^[A-Z]{4}[A-Z0-9]{8}\d{4}$")


def normalize_cnr(cnr: str) -> str:
    value = re.sub(r"[\s-]", "", cnr or "").upper()
    if not _CNR_RE.fullmatch(value):
        raise InputError(
            f"CNR must be 16 characters: 4 letters, 8 letters/digits, 4-digit year; got {cnr!r}"
        )
    return value


def require_code(value: str, field: str) -> str:
    """Portal codes (state, district, ...) are short numeric strings."""
    value = (value or "").strip()
    if not re.fullmatch(r"\d{1,10}", value):
        raise InputError(f"{field} must be a numeric code, got {value!r}")
    return value


def split_complex_value(raw: str) -> tuple[str, list[str]]:
    """Split a court-complex dropdown value like ``1260008@5,6,7@N``.

    The portal's own JS sends only the part before the first ``@``; the middle
    part lists the establishment codes inside the complex.
    """
    parts = raw.split("@")
    code = parts[0].strip()
    establishments = [e.strip() for e in parts[1].split(",") if e.strip()] if len(parts) > 1 else []
    return code, establishments
