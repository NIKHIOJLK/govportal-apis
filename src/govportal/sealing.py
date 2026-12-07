"""Carry a portal session across two stateless Lambda invocations.

A captcha lookup needs two HTTP calls from the API's caller:

1. ``POST /.../captcha``  - we open a portal session and return the captcha image.
2. ``POST /.../lookup``   - the caller sends back the solved text.

The captcha is bound to the *portal's* session cookies, and Lambda keeps no
memory between calls. Rather than add a database, we encrypt the session state
(cookies + rotating tokens) with Fernet (AES-128-CBC + HMAC-SHA256) and hand it
to the caller as an opaque ``session_token``. They return it with the captcha
answer and we rebuild the exact same portal session.

Fernet tokens carry their creation time, so they expire on their own (``ttl``)
and any tampering fails the HMAC check.
"""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from govportal.errors import SessionExpired

_FORMAT_VERSION = 1


class SessionSealer:
    def __init__(
        self,
        key: str | bytes,
        *,
        ttl_seconds: int = 300,
        clock: Callable[[], float] = time.time,
    ) -> None:
        try:
            self._fernet = Fernet(key)
        except (ValueError, TypeError) as exc:
            raise ValueError(
                "session key must be a urlsafe-base64 32-byte Fernet key; "
                "generate one with `govportal keygen`"
            ) from exc
        self.ttl_seconds = ttl_seconds
        self._clock = clock

    @staticmethod
    def generate_key() -> str:
        return Fernet.generate_key().decode()

    def seal(self, portal: str, state: dict[str, Any]) -> str:
        payload = {"v": _FORMAT_VERSION, "portal": portal, "state": state}
        raw = json.dumps(payload, separators=(",", ":")).encode()
        return self._fernet.encrypt_at_time(raw, int(self._clock())).decode()

    def unseal(self, token: str, portal: str) -> dict[str, Any]:
        try:
            raw = self._fernet.decrypt_at_time(
                token.encode(), ttl=self.ttl_seconds, current_time=int(self._clock())
            )
        except InvalidToken:
            raise SessionExpired(
                "session_token is expired or invalid: request a new captcha"
            ) from None
        payload = json.loads(raw)
        if payload.get("v") != _FORMAT_VERSION or payload.get("portal") != portal:
            raise SessionExpired(f"session_token was not issued for {portal}")
        state: dict[str, Any] = payload["state"]
        return state


@dataclass(frozen=True)
class CaptchaChallenge:
    """A captcha image downloaded from a portal, for a human to solve."""

    image: bytes
    media_type: str = "image/png"

    def data_uri(self) -> str:
        encoded = base64.b64encode(self.image).decode()
        return f"data:{self.media_type};base64,{encoded}"
