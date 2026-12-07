"""Turn a DevTools capture into a map of a portal's private API.

Reverse-engineering a portal by hand means answering the same questions every
time. This module answers them mechanically:

1. **Which calls carry data?** Static files and analytics are dropped; XHR/fetch
   calls and form posts are grouped into endpoints. Query-routed apps such as
   ``/?p=casestatus/fillDistrict`` are split per route.
2. **What does each call send?** Query, form and JSON fields, plus any header a
   browser would not add on its own (those are usually anti-bot or auth).
3. **Where did every dynamic value come from?** For each token, header or cookie
   value, find the closest earlier response that contained it: a
   ``Set-Cookie``, a JSON field, a hidden input, a line of JavaScript. That is
   what exposes rotating tokens and secrets scraped from scripts.
4. **Where are the captchas?**
5. **What is the minimum request chain** to reproduce a call?
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, Literal

from govportal.har.model import Exchange

Kind = Literal["api", "captcha", "document", "script", "static", "third-party"]
Location = Literal["query", "form", "json", "header", "cookie"]

#: Headers any browser sends by itself. Everything else on an XHR is a clue.
STANDARD_HEADERS = frozenset({
    "accept", "accept-encoding", "accept-language", "cache-control", "connection",
    "content-length", "content-type", "cookie", "dnt", "host", "if-modified-since",
    "if-none-match", "origin", "pragma", "priority", "referer", "te", "upgrade-insecure-requests",
    "user-agent", "x-requested-with", "sec-ch-ua", "sec-ch-ua-mobile", "sec-ch-ua-platform",
    "sec-fetch-dest", "sec-fetch-mode", "sec-fetch-site", "sec-fetch-user", "sec-gpc",
})  # fmt: skip

_STATIC_EXT = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".webp", ".css",
               ".woff", ".woff2", ".ttf", ".eot", ".map")  # fmt: skip
_THIRD_PARTY = ("google-analytics.com", "googletagmanager.com", "doubleclick.net",
                "gstatic.com", "googleapis.com", "clarity.ms", "facebook.net")  # fmt: skip
_CACHE_BUSTER_NAMES = frozenset({"_", "t", "ts", "rnd", "rand", "nocache", "cb", "v"})
_NUMERIC_RE = re.compile(r"^\d+(?:\.\d+)?$")
_ROUTE_VALUE_RE = re.compile(r"^[A-Za-z_][\w.-]*(?:/[\w.-]+)+$")
_ID_SEGMENT_RE = re.compile(r"^(?:\d+|[0-9a-f]{16,}|[0-9a-f]{8}-[0-9a-f-]{27})$", re.I)
_CAPTCHA_RE = re.compile(r"captcha|securimage", re.I)
_CSRF_RE = re.compile(r"csrf|xsrf|^_token$|authenticity_token", re.I)


# --------------------------------------------------------------------------- data


@dataclass(frozen=True)
class Source:
    """Where a value first appeared before being sent back to the server."""

    exchange: int
    kind: Literal["set-cookie", "json", "body"]
    where: str
    """Cookie name, JSON path ($.app_token) or a snippet of the text just before the value."""


@dataclass
class FieldUse:
    location: Location
    name: str
    values: list[str] = field(default_factory=list)
    sources: list[Source | None] = field(default_factory=list)

    @property
    def varies(self) -> bool:
        return len(set(self.values)) > 1

    @property
    def is_captcha(self) -> bool:
        return bool(_CAPTCHA_RE.search(self.name))

    @property
    def is_csrf(self) -> bool:
        return bool(_CSRF_RE.search(self.name))

    rotates: bool = False
    """Set by :func:`analyze` when this field rotates across *all* endpoints."""

    @property
    def is_rotating(self) -> bool:
        return self.rotates

    def role(self) -> str:
        if self.is_captcha:
            return "captcha answer (typed by a person)"
        found = [s for s in self.sources if s is not None]
        if self.is_rotating:
            return "rotating token"
        if found:
            return "csrf token" if self.is_csrf else "server-issued value"
        if not self.varies:
            return "constant or user input"
        return "user input / client-generated"


@dataclass
class Endpoint:
    label: str
    method: str
    host: str
    path: str
    route: str | None
    kind: Kind
    calls: list[int] = field(default_factory=list)
    statuses: Counter[int] = field(default_factory=Counter)
    response_types: Counter[str] = field(default_factory=Counter)
    response_keys: list[str] = field(default_factory=list)
    fields: dict[tuple[str, str], FieldUse] = field(default_factory=dict)
    cache_busted: bool = False

    def field_list(self, location: Location) -> list[FieldUse]:
        return [f for f in self.fields.values() if f.location == location]

    @property
    def captcha_fields(self) -> list[FieldUse]:
        return [f for f in self.fields.values() if f.is_captcha]


@dataclass
class CookieUse:
    name: str
    set_by: list[int] = field(default_factory=list)
    sent_with: int = 0


@dataclass
class ChainStep:
    exchange: int
    label: str
    provides: list[str] = field(default_factory=list)
    uses: list[str] = field(default_factory=list)


@dataclass
class ApiMap:
    total: int
    hosts: Counter[str]
    exchanges: dict[int, Exchange]
    endpoints: list[Endpoint]
    cookies: list[CookieUse]
    chain: list[ChainStep]
    findings: list[str]


# --------------------------------------------------------------------------- helpers


def classify(ex: Exchange) -> Kind:
    if any(ex.host.endswith(h) for h in _THIRD_PARTY):
        return "third-party"
    if _CAPTCHA_RE.search(ex.url) and (ex.mime.startswith("image/") or ex.resource_type == "image"):
        return "captcha"  # a captcha *image*; an AJAX call named getCaptcha stays "api"
    if ex.resource_type in {"xhr", "fetch"} or ex.method != "GET":
        return "api"
    if ex.resource_type == "script" or "javascript" in ex.mime:
        return "script"
    if ex.path.lower().endswith(_STATIC_EXT) or ex.resource_type in {
        "image", "stylesheet", "font", "media", "manifest", "ping",
    }:  # fmt: skip
        return "static"
    if ex.resource_type == "document" or "html" in ex.mime:
        return "document"
    return "api" if "json" in ex.mime else "static"


def is_cache_buster(name: str, value: str) -> bool:
    """``?0.8312`` (a bare random number) or ``?_=1712345678``."""
    if value == "" and _NUMERIC_RE.match(name):
        return True
    return name in _CACHE_BUSTER_NAMES and bool(_NUMERIC_RE.match(value))


def route_of(ex: Exchange) -> str | None:
    """``p=casestatus/fillDistrict`` for apps that route through one query parameter."""
    for name, value in ex.query:
        if _ROUTE_VALUE_RE.match(value):
            return f"{name}={value}"
    return None


def template_path(path: str) -> str:
    return "/".join("{id}" if _ID_SEGMENT_RE.match(s) else s for s in path.split("/"))


def json_path_of(data: Any, value: str, prefix: str = "$") -> str | None:
    """JSON path of the first string leaf equal to ``value``."""
    if isinstance(data, dict):
        for key, item in data.items():
            found = json_path_of(item, value, f"{prefix}.{key}")
            if found:
                return found
    elif isinstance(data, list):
        for i, item in enumerate(data):
            found = json_path_of(item, value, f"{prefix}[{i}]")
            if found:
                return found
    elif isinstance(data, str) and data == value:
        return prefix
    return None


def _json_leaves(data: Any, prefix: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(data, dict):
        for key, item in data.items():
            yield from _json_leaves(item, f"{prefix}.{key}" if prefix else str(key))
    elif isinstance(data, list):
        for i, item in enumerate(data):
            yield from _json_leaves(item, f"{prefix}[{i}]")
    elif isinstance(data, str | int | float) and not isinstance(data, bool):
        yield prefix, str(data)


def is_traceable(value: str) -> bool:
    """Long or token-like enough that finding it in an earlier response is meaningful."""
    if len(value) >= 10:
        return True
    return len(value) >= 6 and any(c.isdigit() for c in value) and any(c.isalpha() for c in value)


def find_source(value: str, before: int, exchanges: list[Exchange]) -> Source | None:
    """Closest earlier response that contained ``value``."""
    for ex in reversed(exchanges[: before - 1]):
        for name, cookie_value in ex.set_cookies:
            if cookie_value == value:
                return Source(ex.index, "set-cookie", name)
        if ex.body and value in ex.body:
            path = json_path_of(ex.json_response, value) if ex.json_response is not None else None
            if path:
                return Source(ex.index, "json", path)
            at = ex.body.index(value)
            snippet = re.sub(r"\s+", " ", ex.body[max(0, at - 40) : at]).strip()
            return Source(ex.index, "body", snippet[-40:])
    return None


def describe(ex: Exchange, kind: Kind) -> str:
    route = route_of(ex)
    shown = template_path(ex.path) + (f"?{route}" if route else "")
    return f"{ex.method} {shown}" if kind != "document" else f"{ex.method} {shown} (page)"


# --------------------------------------------------------------------------- analysis


def _inputs(ex: Exchange) -> Iterator[tuple[Location, str, str]]:
    for name, value in ex.query:
        if not is_cache_buster(name, value) and not (route_of(ex) or "").startswith(f"{name}="):
            yield "query", name, value
    for name, value in ex.form:
        yield "form", name, value
    if ex.json_body is not None:
        for name, value in _json_leaves(ex.json_body):
            yield "json", name, value
    for lower, value in ex.headers.items():
        if lower not in STANDARD_HEADERS:
            yield "header", ex.header_names.get(lower, lower), value


def analyze(exchanges: list[Exchange]) -> ApiMap:
    kinds = {ex.index: classify(ex) for ex in exchanges}
    endpoints: dict[tuple[str, str, str, str | None], Endpoint] = {}

    for ex in exchanges:
        kind = kinds[ex.index]
        if kind not in {"api", "captcha"}:
            continue
        key = (ex.method, ex.host, template_path(ex.path), route_of(ex))
        ep = endpoints.get(key)
        if ep is None:
            ep = endpoints[key] = Endpoint(
                label=describe(ex, kind),
                method=ex.method,
                host=ex.host,
                path=template_path(ex.path),
                route=key[3],
                kind=kind,
            )
        ep.calls.append(ex.index)
        ep.statuses[ex.status] += 1
        if ex.mime:
            ep.response_types[ex.mime] += 1
        if isinstance(ex.json_response, dict):
            for k in ex.json_response:
                if k not in ep.response_keys:
                    ep.response_keys.append(str(k))
        if any(is_cache_buster(n, v) for n, v in ex.query):
            ep.cache_busted = True
        for location, name, value in _inputs(ex):
            use = ep.fields.setdefault((location, name), FieldUse(location, name))
            use.values.append(value)
            traceable = is_traceable(value) and not use.is_captcha
            use.sources.append(find_source(value, ex.index, exchanges) if traceable else None)

    _mark_rotating(list(endpoints.values()))
    cookies = _cookie_uses(exchanges)
    ordered = sorted(endpoints.values(), key=lambda e: e.calls[0])
    return ApiMap(
        total=len(exchanges),
        hosts=Counter(ex.host for ex in exchanges),
        exchanges={ex.index: ex for ex in exchanges},
        endpoints=ordered,
        cookies=cookies,
        chain=_chain(ordered, exchanges, kinds, cookies),
        findings=_findings(ordered, exchanges, kinds, cookies),
    )


def _mark_rotating(endpoints: list[Endpoint]) -> None:
    """Find tokens that change on every call, looking across endpoints.

    eCourts' ``app_token`` is sent to a different endpoint each time, so a
    per-endpoint view would see one value each and miss the pattern. A field
    rotates when its non-empty values differ and every one of them was handed
    out by a *different* earlier response.
    """
    merged: dict[tuple[str, str], list[tuple[str, Source | None]]] = {}
    for ep in endpoints:
        for key, use in ep.fields.items():
            merged.setdefault(key, []).extend(zip(use.values, use.sources, strict=True))
    for key, pairs in merged.items():
        filled = [(v, s) for v, s in pairs if v]
        sources = [s for _, s in filled]
        rotates = (
            len(filled) >= 2
            and len({v for v, _ in filled}) > 1
            and all(s is not None for s in sources)
            and len({s.exchange for s in sources if s is not None}) > 1
        )
        if rotates:
            for ep in endpoints:
                if key in ep.fields:
                    ep.fields[key].rotates = True


def _cookie_uses(exchanges: list[Exchange]) -> list[CookieUse]:
    uses: dict[str, CookieUse] = {}
    for ex in exchanges:
        for name, _ in ex.set_cookies:
            uses.setdefault(name, CookieUse(name)).set_by.append(ex.index)
        for name, _ in ex.cookies:
            uses.setdefault(name, CookieUse(name)).sent_with += 1
    return [u for u in uses.values() if u.sent_with]


def _chain(
    endpoints: list[Endpoint],
    exchanges: list[Exchange],
    kinds: dict[int, Kind],
    cookies: list[CookieUse],
) -> list[ChainStep]:
    by_index = {ex.index: ex for ex in exchanges}
    steps: dict[int, ChainStep] = {}

    def step(index: int) -> ChainStep:
        if index not in steps:
            steps[index] = ChainStep(index, describe(by_index[index], kinds[index]))
        return steps[index]

    for ep in endpoints:
        first = ep.calls[0]
        current = step(first)
        for use in ep.fields.values():
            source = use.sources[0] if use.sources else None
            name = f"{use.location} `{use.name}`"
            if use.is_captcha:
                current.uses.append(f"{name} (captcha answer)")
            elif source is not None:
                current.uses.append(f"{name} <- #{source.exchange}")
                provider = step(source.exchange)
                label = f"`{use.name}`" + (f" ({source.where})" if source.kind == "json" else "")
                if label not in provider.provides:
                    provider.provides.append(label)
        if ep.kind == "captcha":
            current.provides.append("captcha image for a person to read")
    for cookie in cookies:
        if cookie.set_by:
            provider = step(cookie.set_by[0])
            label = f"cookie `{cookie.name}`"
            if label not in provider.provides:
                provider.provides.append(label)
    return [steps[i] for i in sorted(steps)]


def _findings(
    endpoints: list[Endpoint],
    exchanges: list[Exchange],
    kinds: dict[int, Kind],
    cookies: list[CookieUse],
) -> list[str]:
    by_index = {ex.index: ex for ex in exchanges}
    notes: list[str] = []
    seen: set[str] = set()

    def note(key: str, text: str) -> None:
        if key not in seen:
            seen.add(key)
            notes.append(text)

    for ep in endpoints:
        for use in ep.fields.values():
            found = [s for s in use.sources if s is not None]
            if use.is_rotating and found:
                where = found[-1].where if found[-1].kind == "json" else found[-1].kind
                note(
                    f"rotate:{use.name}",
                    f"`{use.name}` ({use.location}) is a **rotating token**: every call sends the "
                    f"value the previous response returned (`{where}`). A client must read it "
                    "from each response and send it with the next request.",
                )
            if use.location == "header" and found:
                src = found[0]
                origin = describe(by_index[src.exchange], kinds[src.exchange])
                if kinds[src.exchange] == "script":
                    note(
                        f"header:{use.name}",
                        f"Custom header `{use.name}` takes its value from JavaScript "
                        f"`{origin}` (text before it: `{src.where}`). Probably anti-bot: "
                        "scrape it from that script at session start, and re-scrape if "
                        "requests start failing, because it may rotate.",
                    )
                else:
                    note(
                        f"header:{use.name}",
                        f"Custom header `{use.name}` carries a value issued by `{origin}`.",
                    )
            elif use.location == "header" and not found:
                note(
                    f"header:{use.name}",
                    f"Custom header `{use.name}` is sent but its value was not found in any "
                    "earlier response: it may be computed in JavaScript. Search the page's "
                    "scripts (DevTools > Sources > Ctrl+Shift+F) for the header name.",
                )
            if use.is_csrf and found:
                origin = describe(by_index[found[0].exchange], kinds[found[0].exchange])
                note(
                    f"csrf:{use.name}",
                    f"`{use.name}` is a CSRF token issued by `{origin}`: load that page first "
                    "and send its token with every POST.",
                )
        if ep.captcha_fields:
            names = ", ".join(f"`{f.name}`" for f in ep.captcha_fields)
            note(
                f"gate:{ep.label}",
                f"`{ep.label}` is **captcha-gated** ({names}). The captcha is bound to the "
                "session cookies, so fetch the image and submit the answer on the same session.",
            )
        if ep.cache_busted:
            note(
                f"cb:{ep.label}",
                f"`{ep.label}` carries a random cache-buster in its query string; any random "
                "number works.",
            )
        errors = sorted(s for s in ep.statuses if s >= 400)
        if errors:
            note(f"err:{ep.label}", f"`{ep.label}` answered HTTP {errors} during the capture.")

    for cookie in cookies:
        if cookie.set_by:
            origin = describe(by_index[cookie.set_by[0]], kinds[cookie.set_by[0]])
            note(
                f"cookie:{cookie.name}",
                f"Session cookie `{cookie.name}` is set by `{origin}` and sent with "
                f"{cookie.sent_with} request(s). Start every session by loading that URL.",
            )
    return notes
