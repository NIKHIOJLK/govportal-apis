"""Client for the public taxpayer search on the GST portal.

Portal: https://services.gst.gov.in/services/searchtp

Request chain (see docs/field-notes/gst.md)::

    GET  /services/searchtp           -> session cookies (the captcha is bound to them)
    GET  /services/captcha            -> captcha image (a human reads it)
    POST /services/api/search/taxpayerDetails   {"gstin": ..., "captcha": ...}

Captcha-free endpoints::

    GET  /services/api/search/goodservice?gstin=...        HSN/SAC codes a taxpayer deals in
    GET  /commonservices/hsn/search/qsearch?inputText=...  HSN/SAC code directory

Quirks worth knowing:

* Errors arrive as **HTTP 200** with an ``errorCode`` (top-level or nested under
  ``error``). ``SWEB_9000`` means wrong or expired captcha.
* The portal fingerprints clients by page: requests need the ``Referer`` and
  ``Origin`` a browser on the search page would send.
* A captcha is single-use. A second lookup needs a fresh one.
* For unattended, high-volume access the supported route is the official GST
  API through a licensed GSP (developer.gst.gov.in); this client drives the
  public, captcha-gated search page only.
"""

from __future__ import annotations

from types import TracebackType
from typing import Any, Literal

import httpx

from govportal.errors import (
    CaptchaRejected,
    InputError,
    NotFound,
    PortalError,
    UnexpectedResponse,
)
from govportal.gst.gstin import normalize_gstin
from govportal.gst.models import GoodsOrService, HSNCode, Taxpayer
from govportal.http import NO_RETRY, PortalSession
from govportal.parsing import clean
from govportal.sealing import CaptchaChallenge

ORIGIN = "https://services.gst.gov.in"
SERVICES = f"{ORIGIN}/services"
SEARCH_PAGE = f"{SERVICES}/searchtp"
CAPTCHA_URL = f"{SERVICES}/captcha"
TAXPAYER_URL = f"{SERVICES}/api/search/taxpayerDetails"
GOODS_URL = f"{SERVICES}/api/search/goodservice"
HSN_URL = f"{ORIGIN}/commonservices/hsn/search/qsearch"

#: Portal error codes whose meaning has been confirmed.
_KNOWN_ERRORS = {
    "SWEB_9000": "invalid or expired captcha",
    "SWEB_9035": "account is locked",
}

_JSON_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Referer": SEARCH_PAGE,
    "X-Requested-With": "XMLHttpRequest",
}


def _json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        raise UnexpectedResponse(
            f"GST portal sent non-JSON ({response.headers.get('content-type')}): "
            f"{clean(response.text)[:120]!r}"
        ) from None


def raise_for_portal_error(payload: Any) -> None:
    """The GST portal reports failures inside a 200 response; surface them."""
    if not isinstance(payload, dict):
        return
    error = payload.get("error")
    nested: dict[str, Any] = error if isinstance(error, dict) else {}
    code = nested.get("errorCode") or payload.get("errorCode")
    if not code:
        return
    code = str(code)
    message = (
        nested.get("message")
        or payload.get("message")
        or _KNOWN_ERRORS.get(code)
        or "the portal rejected the request"
    )
    if code == "SWEB_9000":
        raise CaptchaRejected(f"GST portal: {message}", portal_code=code)
    raise PortalError(f"GST portal error {code}: {message}", portal_code=code)


def _unwrap(payload: Any) -> Any:
    """Some list endpoints wrap their answer as {"status": 1, "data": ...}."""
    if isinstance(payload, dict) and "data" in payload and "status" in payload:
        return payload["data"]
    return payload


class GSTClient:
    portal = "gst"
    base_url = ORIGIN

    def __init__(self, session: PortalSession | None = None) -> None:
        self._http = session or PortalSession(self.base_url)
        self._opened = False

    def __enter__(self) -> GSTClient:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._http.close()

    def open(self) -> None:
        self._http.get(SEARCH_PAGE)
        self._opened = True

    # -- captcha-gated -------------------------------------------------------

    def fetch_captcha(self) -> CaptchaChallenge:
        if not self._opened:
            self.open()
        response = self._http.get(
            CAPTCHA_URL,
            headers={"Accept": "image/avif,image/webp,image/png,*/*;q=0.8", "Referer": SEARCH_PAGE},
        )
        media_type = response.headers.get("content-type", "").split(";")[0].strip()
        if not media_type.startswith("image/"):
            raise UnexpectedResponse(f"captcha endpoint returned {media_type or 'no content-type'}")
        return CaptchaChallenge(image=response.content, media_type=media_type)

    def taxpayer(self, gstin: str, captcha: str) -> Taxpayer:
        gstin = normalize_gstin(gstin)
        captcha = (captcha or "").strip()
        if not captcha:
            raise InputError("captcha text is required")
        if not self._opened:
            raise InputError("call fetch_captcha() on this session before taxpayer()")
        response = self._http.post(
            TAXPAYER_URL,
            json={"gstin": gstin, "captcha": captcha},
            headers={**_JSON_HEADERS, "Origin": ORIGIN},
            retry=NO_RETRY,  # the captcha is single-use
        )
        payload = _json(response)
        raise_for_portal_error(payload)
        if not isinstance(payload, dict) or not payload.get("gstin"):
            raise NotFound(f"GST portal returned no taxpayer for {gstin}")
        return Taxpayer.from_portal(payload)

    # -- captcha-free --------------------------------------------------------

    def goods_and_services(self, gstin: str) -> list[GoodsOrService]:
        gstin = normalize_gstin(gstin)
        if not self._opened:
            self.open()
        payload = _json(self._http.get(GOODS_URL, params={"gstin": gstin}, headers=_JSON_HEADERS))
        raise_for_portal_error(payload)
        body = _unwrap(payload)
        if not isinstance(body, dict):
            raise UnexpectedResponse("goodservice answer is not an object")
        items: list[GoodsOrService] = []
        for entry in body.get("bzsdtls") or []:  # services: SAC codes
            if isinstance(entry, dict) and entry.get("saccd"):
                items.append(
                    GoodsOrService(
                        code=str(entry["saccd"]), description=entry.get("sdes"), kind="service"
                    )
                )
        for entry in body.get("bzgddtls") or []:  # goods: HSN codes
            if isinstance(entry, dict) and entry.get("hsncd"):
                items.append(
                    GoodsOrService(
                        code=str(entry["hsncd"]), description=entry.get("gdes"), kind="goods"
                    )
                )
        return items

    def search_hsn(
        self, text: str, *, by: Literal["code", "description"] = "code", goods: bool = True
    ) -> list[HSNCode]:
        """Search the HSN (goods) / SAC (services) code directory. No session needed.

        A description search *requires* a category (P = goods, S = services):
        without one the portal answers an empty list instead of an error.
        """
        text = (text or "").strip()
        if len(text) < 2:
            raise InputError("search text must be at least 2 characters")
        params = {
            "inputText": text,
            "selectedType": "byCode" if by == "code" else "byDesc",
            "category": "null" if by == "code" else ("P" if goods else "S"),
        }
        payload = _json(self._http.get(HSN_URL, params=params, headers=_JSON_HEADERS))
        raise_for_portal_error(payload)
        rows = payload.get("data") if isinstance(payload, dict) else None
        return [
            HSNCode(code=str(r["c"]), description=clean(str(r.get("n", ""))))
            for r in rows or []
            if isinstance(r, dict) and r.get("c")
        ]

    # -- carry the session between Lambda invocations ------------------------

    def export_state(self) -> dict[str, Any]:
        return {"cookies": self._http.export_cookies()}

    @classmethod
    def from_state(cls, state: dict[str, Any], session: PortalSession | None = None) -> GSTClient:
        client = cls(session)
        client._http.import_cookies(state.get("cookies", []))
        client._opened = True
        return client
