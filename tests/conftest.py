"""Shared test helpers.

Unit tests never touch the network: respx intercepts every httpx request and
answers from the synthetic fixtures in tests/fixtures/. Tests that do call the
real portals live in tests/live/ and only run with `pytest -m live`.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from govportal.http import PortalSession, RetryPolicy

FIXTURES = Path(__file__).parent / "fixtures"


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def no_sleep(_: float) -> None:
    """Retries and throttling call sleep(); tests should not wait for real."""


def fast_session(base_url: str, attempts: int = 3) -> PortalSession:
    return PortalSession(
        base_url, min_interval=0, sleep=no_sleep, retry=RetryPolicy(attempts=attempts)
    )


@pytest.fixture
def session_factory() -> Callable[..., PortalSession]:
    return fast_session
