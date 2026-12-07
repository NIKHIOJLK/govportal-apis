"""Smoke tests against the REAL portals. Skipped unless you ask for them:

    pytest -m live -v

Run them from an Indian network: the portals tend to refuse foreign IPs, which
is also why GitHub-hosted CI (US/EU runners) cannot run them. They only use
captcha-free endpoints, a handful of requests each, with the client's normal
throttling. Run them after any portal change, and before an interview demo.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from govportal.ecourts import ECourtsClient
from govportal.gst import GSTClient
from govportal.nclat import NCLATClient

pytestmark = pytest.mark.live


def test_ecourts_cascade() -> None:
    with ECourtsClient() as court:
        states = court.list_states()
        assert len(states) > 20, "state dropdown looks wrong"
        maharashtra = next(s for s in states if s.name.lower() == "maharashtra")
        districts = court.list_districts(maharashtra.code)
        assert any(d.name.lower() == "pune" for d in districts)
        assert court.antibot_headers, "components.js anti-bot headers not found"


def test_ecourts_captcha_image() -> None:
    with ECourtsClient() as court:
        assert court.fetch_captcha().media_type.startswith("image/")


def test_gst_hsn_directory() -> None:
    with GSTClient() as gst:
        codes = gst.search_hsn("8471")
    assert any(c.code.startswith("8471") for c in codes)


def test_gst_captcha_image() -> None:
    with GSTClient() as gst:
        assert gst.fetch_captcha().media_type.startswith("image/")


def test_nclat_recent_week() -> None:
    end = date.today()
    with NCLATClient() as nclat:
        cases = nclat.search_by_order_date("delhi", end - timedelta(days=7), end)
    assert isinstance(cases, list)  # may be empty on holidays; must not raise
