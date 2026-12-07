"""Load a HAR file (the "Save all as HAR" export from browser DevTools).

HAR is JSON: ``log.entries`` holds one object per request with its headers,
cookies, body and the full response. This module flattens each entry into an
:class:`Exchange` that is easy to search.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

_TEXT_MIME_RE = re.compile(r"(text/|json|javascript|xml|x-www-form-urlencoded)", re.I)


@dataclass
class Exchange:
    """One request/response pair from the capture."""

    index: int
    method: str
    url: str
    host: str
    path: str
    query: list[tuple[str, str]]
    headers: dict[str, str]
    """Request headers, keyed by lower-case name."""
    header_names: dict[str, str]
    """lower-case name -> name as the browser wrote it."""
    cookies: list[tuple[str, str]]
    form: list[tuple[str, str]]
    json_body: Any
    status: int
    mime: str
    set_cookies: list[tuple[str, str]]
    body: str
    resource_type: str
    json_response: Any = field(default=None, repr=False)

    @property
    def target(self) -> str:
        """Path plus query, the way it appears in a request line."""
        query = urlsplit(self.url).query
        return f"{self.path}?{query}" if query else self.path


def _decode_body(content: dict[str, Any]) -> str:
    text = content.get("text") or ""
    mime = content.get("mimeType") or ""
    if not text or not _TEXT_MIME_RE.search(mime):
        return ""  # images, fonts, PDFs: nothing useful to search
    if content.get("encoding") == "base64":
        try:
            return base64.b64decode(text).decode("utf-8", errors="replace")
        except (binascii.Error, ValueError):
            return ""
    return str(text)


def _set_cookies(response: dict[str, Any]) -> list[tuple[str, str]]:
    cookies = [
        (c["name"], c.get("value", "")) for c in response.get("cookies") or [] if "name" in c
    ]
    if cookies:
        return cookies
    # Some browsers leave "cookies" empty: fall back to raw Set-Cookie headers.
    found = []
    for header in response.get("headers") or []:
        if header.get("name", "").lower() == "set-cookie":
            first = header.get("value", "").split(";", 1)[0]
            name, _, value = first.partition("=")
            if name.strip():
                found.append((name.strip(), value.strip()))
    return found


def _guess_resource_type(entry: dict[str, Any], headers: dict[str, str], mime: str) -> str:
    declared = entry.get("_resourceType")  # Chrome/Edge write this; Firefox does not
    if declared:
        return str(declared).lower()
    if headers.get("x-requested-with", "").lower() == "xmlhttprequest":
        return "xhr"
    for marker, kind in (("html", "document"), ("javascript", "script"), ("css", "stylesheet"),
                         ("image", "image"), ("font", "font"), ("json", "fetch")):  # fmt: skip
        if marker in mime:
            return kind
    return "other"


def _started(entry: dict[str, Any]) -> datetime:
    raw = str(entry.get("startedDateTime", "1970-01-01T00:00:00Z")).replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return datetime.fromisoformat("1970-01-01T00:00:00+00:00")


def _exchange(index: int, entry: dict[str, Any]) -> Exchange:
    request = entry.get("request", {})
    response = entry.get("response", {})
    parts = urlsplit(request.get("url", ""))
    headers: dict[str, str] = {}
    header_names: dict[str, str] = {}
    for h in request.get("headers") or []:
        name = str(h.get("name", ""))
        if not name or name.startswith(":"):  # HTTP/2 pseudo-headers such as :authority
            continue
        headers[name.lower()] = str(h.get("value", ""))
        header_names[name.lower()] = name

    post = request.get("postData") or {}
    post_mime = str(post.get("mimeType", ""))
    form: list[tuple[str, str]] = []
    json_body: Any = None
    if post.get("params"):
        form = [(p.get("name", ""), p.get("value", "")) for p in post["params"]]
    elif "x-www-form-urlencoded" in post_mime and post.get("text"):
        form = parse_qsl(post["text"], keep_blank_values=True)
    elif "json" in post_mime and post.get("text"):
        try:
            json_body = json.loads(post["text"])
        except json.JSONDecodeError:
            json_body = None

    content = response.get("content") or {}
    mime = str(content.get("mimeType") or "").split(";")[0].strip().lower()
    body = _decode_body(content)
    json_response: Any = None
    if body and ("json" in mime or body.lstrip().startswith(("{", "["))):
        try:
            json_response = json.loads(body)
        except json.JSONDecodeError:
            json_response = None

    return Exchange(
        index=index,
        method=str(request.get("method", "GET")).upper(),
        url=str(request.get("url", "")),
        host=parts.hostname or "",
        path=parts.path or "/",
        query=parse_qsl(parts.query, keep_blank_values=True),
        headers=headers,
        header_names=header_names,
        cookies=[
            (c["name"], c.get("value", "")) for c in request.get("cookies") or [] if "name" in c
        ],
        form=form,
        json_body=json_body,
        status=int(response.get("status") or 0),
        mime=mime,
        set_cookies=_set_cookies(response),
        body=body,
        resource_type=_guess_resource_type(entry, headers, mime),
        json_response=json_response,
    )


def load_har(source: str | Path | dict[str, Any]) -> list[Exchange]:
    """Read a HAR file (or an already-parsed dict) into time-ordered exchanges."""
    if isinstance(source, dict):
        data = source
    else:
        with Path(source).open(encoding="utf-8") as fh:
            data = json.load(fh)
    try:
        entries = data["log"]["entries"]
    except (KeyError, TypeError):
        raise ValueError("not a HAR file: expected log.entries") from None
    ordered = sorted(entries, key=_started)
    return [_exchange(i + 1, entry) for i, entry in enumerate(ordered)]
