from __future__ import annotations

import pytest

from govportal.errors import SessionExpired
from govportal.sealing import CaptchaChallenge, SessionSealer

KEY = SessionSealer.generate_key()


class Clock:
    def __init__(self) -> None:
        self.now = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now


def test_round_trip() -> None:
    sealer = SessionSealer(KEY)
    state = {"cookies": [{"name": "SESSID", "value": "x"}], "app_token": "abc"}
    assert sealer.unseal(sealer.seal("ecourts", state), "ecourts") == state


def test_token_is_opaque() -> None:
    token = SessionSealer(KEY).seal("ecourts", {"app_token": "very-secret-value"})
    assert "very-secret-value" not in token


def test_expired_token_is_rejected() -> None:
    clock = Clock()
    sealer = SessionSealer(KEY, ttl_seconds=300, clock=clock)
    token = sealer.seal("gst", {})
    clock.now += 301
    with pytest.raises(SessionExpired):
        sealer.unseal(token, "gst")


def test_tampered_token_is_rejected() -> None:
    sealer = SessionSealer(KEY)
    token = sealer.seal("gst", {"a": 1})
    tampered = token[:-6] + ("A" if token[-6] != "A" else "B") + token[-5:]
    with pytest.raises(SessionExpired):
        sealer.unseal(tampered, "gst")


def test_token_from_another_key_is_rejected() -> None:
    token = SessionSealer(SessionSealer.generate_key()).seal("gst", {})
    with pytest.raises(SessionExpired):
        SessionSealer(KEY).unseal(token, "gst")


def test_token_cannot_be_replayed_against_another_portal() -> None:
    sealer = SessionSealer(KEY)
    with pytest.raises(SessionExpired, match="ecourts"):
        sealer.unseal(sealer.seal("gst", {}), "ecourts")


def test_bad_key_is_explained() -> None:
    with pytest.raises(ValueError, match="keygen"):
        SessionSealer("not-a-key")


def test_captcha_data_uri() -> None:
    assert CaptchaChallenge(b"\x89PNG", "image/png").data_uri() == "data:image/png;base64,iVBORw=="
