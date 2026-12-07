"""Client for the eCourts district-court portal.

Request chain for a CNR lookup (each step needs what the previous one returned)::

    GET  /ecourtindia_v6/                      -> SERVICES_SESSID cookie, link to components.js
    GET  /ecourtindia_v6/js/components.js?v=.. -> anti-bot header names + secret
    POST /ecourtindia_v6/?p=casestatus/getCaptcha  -> first app_token
    GET  /ecourtindia_v6/vendor/securimage/securimage_show.php?<rand> -> captcha image
         (a human reads it)
    POST /ecourtindia_v6/?p=cnr_status/searchByCNR  cino + fcaptcha_code + app_token
         -> JSON envelope whose casetype_list field is the case page HTML

Usage::

    with ECourtsClient() as court:
        print(court.list_districts("8"))           # no captcha needed
        captcha = court.fetch_captcha()            # show captcha.image to a person
        case = court.case_by_cnr("MHAU019999992015", "x7k2p")
"""

from __future__ import annotations

import logging
import random
from types import TracebackType
from typing import Any

from govportal.ecourts import endpoints as ep
from govportal.ecourts.models import CaseDetail, CourtComplex, Option
from govportal.ecourts.parser import (
    find_case_html,
    parse_case_detail,
    parse_envelope,
    parse_options,
    parse_state_dropdown,
    to_court_complex,
)
from govportal.errors import InputError, InvalidRequest, PortalError, UnexpectedResponse
from govportal.http import NO_RETRY, PortalSession
from govportal.sealing import CaptchaChallenge

log = logging.getLogger(__name__)


class ECourtsClient:
    portal = "ecourts"
    base_url = ep.HOME_URL

    def __init__(self, session: PortalSession | None = None) -> None:
        self._http = session or PortalSession(self.base_url)
        self.app_token = ""
        self.antibot_headers: dict[str, str] = {}
        self._home_html = ""
        self._opened = False

    def __enter__(self) -> ECourtsClient:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._http.close()

    # -- session setup -----------------------------------------------------

    def open(self) -> None:
        """Start a portal session: cookie, anti-bot headers, first app_token."""
        self._load_home()
        self._scrape_antibot_headers()
        try:
            # Captcha-free call whose only job here is to hand out an app_token.
            self._ajax(ep.GET_CAPTCHA, {})
        except PortalError as exc:
            log.warning("getCaptcha did not return an app_token (continuing): %s", exc)
        self._opened = True

    def _ensure_open(self) -> None:
        if not self._opened:
            self.open()

    def _load_home(self) -> None:
        self._home_html = self._http.get(ep.HOME_URL).text

    def _scrape_antibot_headers(self) -> bool:
        """Read the anti-bot headers from components.js. Returns True if they changed."""
        js_url = ep.components_js_url(self._home_html)
        js = self._http.get(js_url, headers={"Referer": ep.HOME_URL}).text
        headers = ep.parse_antibot_headers(js)
        if not headers:
            log.warning("no anti-bot headers found in %s; the portal may have changed", js_url)
            return False
        changed = headers != self.antibot_headers
        self.antibot_headers = headers
        return changed

    def _refresh_antibot_headers(self) -> bool:
        """After a rejection: re-scrape, and if nothing changed, reload the home page
        first, because it may now link a newer build (components.js?v=...)."""
        if self._scrape_antibot_headers():
            return True
        self._load_home()
        return self._scrape_antibot_headers()

    def _ajax(
        self, action: str, fields: dict[str, str], *, captcha_sent: bool = False
    ) -> dict[str, Any]:
        """POST one AJAX call the way the portal's ajaxCall() does, and rotate app_token."""

        def send() -> dict[str, Any]:
            form = {**fields, "ajax_req": "true", "app_token": self.app_token}
            headers = {
                "Accept": "application/json, text/javascript, */*; q=0.01",
                "Origin": ep.ORIGIN,
                "Referer": ep.HOME_URL,
                "X-Requested-With": "XMLHttpRequest",
                **self.antibot_headers,
            }
            response = self._http.post(
                ep.ajax_url(action),
                data=form,
                headers=headers,
                retry=NO_RETRY if captcha_sent else None,
            )
            return parse_envelope(response.text, captcha_sent=captcha_sent)

        try:
            data = send()
        except InvalidRequest:
            # Almost always the hourly anti-bot secret rotation: re-scrape and replay once.
            if not self._refresh_antibot_headers():
                raise
            log.info("anti-bot headers rotated mid-session; retrying %s", action)
            data = send()

        token = data.get("app_token")
        if isinstance(token, str) and token:
            self.app_token = token
        return data

    # -- captcha-free lookups ------------------------------------------------

    def list_states(self) -> list[Option]:
        if not self._home_html:
            self._load_home()
        states = parse_state_dropdown(self._home_html)
        if not states:
            raise UnexpectedResponse("state dropdown #sess_state_code missing from the home page")
        return states

    def list_districts(self, state_code: str) -> list[Option]:
        state_code = ep.require_code(state_code, "state_code")
        self._ensure_open()
        data = self._ajax(ep.FILL_DISTRICT, {"state_code": state_code})
        return parse_options(str(data.get("dist_list", "")))

    def list_complexes(self, state_code: str, dist_code: str) -> list[CourtComplex]:
        state_code = ep.require_code(state_code, "state_code")
        dist_code = ep.require_code(dist_code, "dist_code")
        self._ensure_open()
        # The portal's own page always fills districts first; the server keeps
        # that selection in the PHP session, so we do the same.
        self._ajax(ep.FILL_DISTRICT, {"state_code": state_code})
        data = self._ajax(ep.FILL_COMPLEX, {"state_code": state_code, "dist_code": dist_code})
        return [to_court_complex(o) for o in parse_options(str(data.get("complex_list", "")))]

    # -- captcha-gated lookups ----------------------------------------------

    def fetch_captcha(self) -> CaptchaChallenge:
        """Download a captcha bound to this session. A person must read it."""
        self._ensure_open()
        # The browser appends Math.random() as a bare query string to dodge caches.
        url = f"{ep.CAPTCHA_IMAGE_URL}?{random.random()}"
        response = self._http.get(url, headers={"Referer": ep.HOME_URL})
        media_type = response.headers.get("content-type", "").split(";")[0].strip()
        if not media_type.startswith("image/"):
            raise UnexpectedResponse(f"captcha endpoint returned {media_type or 'no content-type'}")
        return CaptchaChallenge(image=response.content, media_type=media_type)

    def case_by_cnr(self, cnr: str, captcha: str) -> CaseDetail:
        """Full case record for a CNR. ``captcha`` is the text a person read."""
        cnr = ep.normalize_cnr(cnr)
        captcha = (captcha or "").strip()
        if not captcha:
            raise InputError("captcha text is required")
        if not self._opened:
            raise InputError("call fetch_captcha() on this session before case_by_cnr()")
        data = self._ajax(
            ep.SEARCH_BY_CNR, {"cino": cnr, "fcaptcha_code": captcha}, captcha_sent=True
        )
        return parse_case_detail(find_case_html(data), cnr=cnr)

    # -- carry the session between Lambda invocations ------------------------

    def export_state(self) -> dict[str, Any]:
        return {
            "cookies": self._http.export_cookies(),
            "app_token": self.app_token,
            "antibot_headers": self.antibot_headers,
        }

    @classmethod
    def from_state(
        cls, state: dict[str, Any], session: PortalSession | None = None
    ) -> ECourtsClient:
        client = cls(session)
        client._http.import_cookies(state.get("cookies", []))
        client.app_token = str(state.get("app_token", ""))
        client.antibot_headers = dict(state.get("antibot_headers", {}))
        client._opened = True
        return client
