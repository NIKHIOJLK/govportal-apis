"""AWS Lambda entry point: one function behind an API Gateway HTTP API (payload v2).

Routes::

    GET  /health
    GET  /ecourts/states
    GET  /ecourts/districts?state_code=1
    GET  /ecourts/complexes?state_code=1&dist_code=25
    POST /ecourts/cnr/captcha          -> {captcha_image, session_token, expires_in}
    POST /ecourts/cnr                  {cnr, captcha, session_token} -> case record
    GET  /gst/validate?gstin=...       (offline check digit)
    GET  /gst/goods-services?gstin=...
    GET  /gst/hsn?q=8471[&by=description&kind=goods|services]
    POST /gst/taxpayer/captcha         -> {captcha_image, session_token, expires_in}
    POST /gst/taxpayer                 {gstin, captcha, session_token} -> taxpayer
    GET  /nclat/judgments?location=delhi&from=2026-11-01&to=2026-11-30

Lambda keeps nothing between calls. A captcha lookup is two calls; the portal
session in between travels inside the encrypted ``session_token`` (see
govportal/sealing.py), so there is no database to run.
"""

from __future__ import annotations

import base64
import hmac
import json
import logging
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from govportal import __version__
from govportal.ecourts import ECourtsClient
from govportal.errors import InputError, PortalError
from govportal.gst import GSTClient, decode_gstin
from govportal.http import PortalSession, RetryPolicy
from govportal.nclat import NCLATClient
from govportal.sealing import SessionSealer

log = logging.getLogger("govportal.api")
log.setLevel(os.environ.get("LOG_LEVEL", "INFO"))


# --------------------------------------------------------------------------- request


@dataclass
class Request:
    method: str
    path: str
    query: dict[str, str]
    headers: dict[str, str]
    body: dict[str, Any]

    @classmethod
    def from_event(cls, event: dict[str, Any]) -> Request:
        http = event.get("requestContext", {}).get("http", {})
        raw = event.get("body") or ""
        if raw and event.get("isBase64Encoded"):
            raw = base64.b64decode(raw).decode("utf-8")
        try:
            body = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            raise InputError("request body must be JSON") from None
        if not isinstance(body, dict):
            raise InputError("request body must be a JSON object")
        return cls(
            method=str(http.get("method", "GET")).upper(),
            path=str(event.get("rawPath", "/")).rstrip("/") or "/",
            query=dict(event.get("queryStringParameters") or {}),
            headers={k.lower(): v for k, v in (event.get("headers") or {}).items()},
            body=body,
        )

    def arg(self, name: str) -> str:
        value = (self.query.get(name) or "").strip()
        if not value:
            raise InputError(f"query parameter {name!r} is required")
        return value

    def date_arg(self, name: str) -> date:
        try:
            return date.fromisoformat(self.arg(name))
        except ValueError:
            raise InputError(f"{name} must be a date like 2026-11-30") from None


class CnrLookup(BaseModel):
    cnr: str
    captcha: str = Field(min_length=1, max_length=12)
    session_token: str


class GstLookup(BaseModel):
    gstin: str
    captcha: str = Field(min_length=1, max_length=12)
    session_token: str


# --------------------------------------------------------------------------- config


def _secret(name: str) -> str | None:
    """Read NAME from the environment, or from the SSM parameter named by NAME_PARAM."""
    if os.environ.get(name):
        return os.environ[name]
    parameter = os.environ.get(f"{name}_PARAM")
    if not parameter:
        return None
    import boto3  # in the Lambda runtime already; imported lazily for local runs

    response = boto3.client("ssm").get_parameter(Name=parameter, WithDecryption=True)
    return str(response["Parameter"]["Value"])


@lru_cache(maxsize=1)
def sealer() -> SessionSealer:
    key = _secret("SESSION_KEY")
    if not key:
        raise RuntimeError("SESSION_KEY or SESSION_KEY_PARAM must be configured")
    return SessionSealer(key, ttl_seconds=int(os.environ.get("SESSION_TTL_SECONDS", "300")))


@lru_cache(maxsize=1)
def api_key() -> str | None:
    return _secret("API_KEY")


def portal_session(base_url: str) -> PortalSession:
    """Tighter limits than the CLI: API Gateway gives up after 30 seconds."""
    return PortalSession(
        base_url,
        timeout=float(os.environ.get("PORTAL_TIMEOUT_SECONDS", "10")),
        min_interval=0.3,
        retry=RetryPolicy(attempts=2, backoff_base=0.3),
    )


# --------------------------------------------------------------------------- routes


def _challenge(client: ECourtsClient | GSTClient) -> dict[str, Any]:
    challenge = client.fetch_captcha()
    return {
        "captcha_image": challenge.data_uri(),
        "session_token": sealer().seal(client.portal, client.export_state()),
        "expires_in": sealer().ttl_seconds,
    }


def health(_: Request) -> Any:
    return {"status": "ok", "version": __version__}


def ecourts_states(_: Request) -> Any:
    with ECourtsClient(portal_session(ECourtsClient.base_url)) as court:
        return court.list_states()


def ecourts_districts(req: Request) -> Any:
    with ECourtsClient(portal_session(ECourtsClient.base_url)) as court:
        return court.list_districts(req.arg("state_code"))


def ecourts_complexes(req: Request) -> Any:
    with ECourtsClient(portal_session(ECourtsClient.base_url)) as court:
        return court.list_complexes(req.arg("state_code"), req.arg("dist_code"))


def ecourts_captcha(_: Request) -> Any:
    with ECourtsClient(portal_session(ECourtsClient.base_url)) as court:
        return _challenge(court)


def ecourts_cnr(req: Request) -> Any:
    body = CnrLookup.model_validate(req.body)
    state = sealer().unseal(body.session_token, ECourtsClient.portal)
    with ECourtsClient.from_state(state, portal_session(ECourtsClient.base_url)) as court:
        return court.case_by_cnr(body.cnr, body.captcha)


def gst_validate(req: Request) -> Any:
    return decode_gstin(req.arg("gstin"))


def gst_goods(req: Request) -> Any:
    with GSTClient(portal_session(GSTClient.base_url)) as gst:
        return gst.goods_and_services(req.arg("gstin"))


def gst_hsn(req: Request) -> Any:
    by = req.query.get("by", "code")
    if by not in {"code", "description"}:
        raise InputError("by must be 'code' or 'description'")
    goods = req.query.get("kind", "goods") != "services"
    with GSTClient(portal_session(GSTClient.base_url)) as gst:
        return gst.search_hsn(req.arg("q"), by=by, goods=goods)  # type: ignore[arg-type]


def gst_captcha(_: Request) -> Any:
    with GSTClient(portal_session(GSTClient.base_url)) as gst:
        return _challenge(gst)


def gst_taxpayer(req: Request) -> Any:
    body = GstLookup.model_validate(req.body)
    state = sealer().unseal(body.session_token, GSTClient.portal)
    with GSTClient.from_state(state, portal_session(GSTClient.base_url)) as gst:
        return gst.taxpayer(body.gstin, body.captcha)


def nclat_judgments(req: Request) -> Any:
    with NCLATClient(portal_session(NCLATClient.base_url)) as nclat:
        return list(
            nclat.iter_judgments(req.arg("location"), req.date_arg("from"), req.date_arg("to"))
        )


ROUTES: dict[tuple[str, str], Callable[[Request], Any]] = {
    ("GET", "/health"): health,
    ("GET", "/ecourts/states"): ecourts_states,
    ("GET", "/ecourts/districts"): ecourts_districts,
    ("GET", "/ecourts/complexes"): ecourts_complexes,
    ("POST", "/ecourts/cnr/captcha"): ecourts_captcha,
    ("POST", "/ecourts/cnr"): ecourts_cnr,
    ("GET", "/gst/validate"): gst_validate,
    ("GET", "/gst/goods-services"): gst_goods,
    ("GET", "/gst/hsn"): gst_hsn,
    ("POST", "/gst/taxpayer/captcha"): gst_captcha,
    ("POST", "/gst/taxpayer"): gst_taxpayer,
    ("GET", "/nclat/judgments"): nclat_judgments,
}


# --------------------------------------------------------------------------- entry point


def _jsonable(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, list | tuple):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    return value


def _response(status: int, payload: Any) -> dict[str, Any]:
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json", "cache-control": "no-store"},
        "body": json.dumps(payload, ensure_ascii=False),
    }


def _authorised(req: Request) -> bool:
    expected = api_key()
    if not expected:
        return True  # no key configured: open (local development)
    given = req.headers.get("x-api-key", "")
    return hmac.compare_digest(given.encode(), expected.encode())


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    started = time.perf_counter()
    request_id = getattr(context, "aws_request_id", "-")
    method = path = "-"
    status = 500
    try:
        req = Request.from_event(event)
        method, path = req.method, req.path
        if not _authorised(req):
            status = 401
            return _response(
                status, {"error": "unauthorised", "message": "missing or wrong x-api-key"}
            )
        route = ROUTES.get((req.method, req.path))
        if route is None:
            status = 405 if any(p == req.path for _, p in ROUTES) else 404
            return _response(status, {"error": "no_route", "message": f"{req.method} {req.path}"})
        result = route(req)
        status = 200
        return _response(status, _jsonable(result))
    except ValidationError as exc:
        status = 400
        details = [
            {"field": ".".join(map(str, e["loc"])), "problem": e["msg"]} for e in exc.errors()
        ]
        return _response(
            status, {"error": "invalid_input", "message": "bad request body", "details": details}
        )
    except PortalError as exc:
        status = exc.http_status
        return _response(
            status, {"error": exc.code, "message": exc.message, "portal_code": exc.portal_code}
        )
    except Exception:
        log.exception("unhandled error")
        return _response(500, {"error": "internal_error", "request_id": request_id})
    finally:
        # One structured line per request: CloudWatch Logs Insights can query these fields.
        log.info(json.dumps({
            "request_id": request_id, "method": method, "path": path, "status": status,
            "ms": round((time.perf_counter() - started) * 1000),
        }))  # fmt: skip
