"""Parse the NCLAT display-board search results.

The search answers with an HTML fragment: a table with one row per case, and
next to each case a small form of hidden inputs (``filing_no``, ``order_date``,
``order_type``) that the "View Order" button posts to download the PDF.
"""

from __future__ import annotations

import json
import re

from bs4 import BeautifulSoup, Tag

from govportal.errors import PortalError
from govportal.nclat.models import NCLATCase, OrderRef
from govportal.parsing import clean

_VERSUS_RE = re.compile(r"\s+vs\.?\s+", re.I)


def find_csrf_token(html: str) -> str | None:
    """Laravel puts the CSRF token in a hidden input and/or a meta tag."""
    soup = BeautifulSoup(html or "", "html.parser")
    field = soup.find("input", attrs={"name": "_token"})
    if isinstance(field, Tag) and field.get("value"):
        return str(field["value"])
    meta = soup.find("meta", attrs={"name": "csrf-token"})
    if isinstance(meta, Tag) and meta.get("content"):
        return str(meta["content"])
    return None


def raise_for_json_error(text: str) -> None:
    """Validation failures come back as JSON ``{"status": false, "errors": ...}``."""
    stripped = text.lstrip()
    if not stripped.startswith("{"):
        return
    try:
        data = json.loads(stripped)
    except json.JSONDecodeError:
        return
    if isinstance(data, dict) and data.get("status") is False:
        detail = data.get("errors") or data.get("message") or "request rejected"
        raise PortalError(f"NCLAT rejected the search: {detail}")


def _input_value(start: Tag, name: str) -> str | None:
    found = start.find_next("input", attrs={"name": name})
    return str(found.get("value", "")) if isinstance(found, Tag) else None


def parse_order_refs(soup: BeautifulSoup) -> dict[str, list[OrderRef]]:
    """Map filing_no -> orders, from the hidden-input forms behind "View Order"."""
    refs: dict[str, list[OrderRef]] = {}
    for filing_input in soup.find_all("input", attrs={"name": "filing_no"}):
        if not isinstance(filing_input, Tag):
            continue
        filing_no = str(filing_input.get("value", "")).strip()
        order_date = _input_value(filing_input, "order_date")
        order_type = _input_value(filing_input, "order_type")
        if filing_no and order_date and order_type:
            refs.setdefault(filing_no, []).append(
                OrderRef(filing_no=filing_no, order_date=order_date, order_type=order_type)
            )
    return refs


def parse_search_results(html: str, *, location: str) -> list[NCLATCase]:
    soup = BeautifulSoup(html or "", "html.parser")
    orders = parse_order_refs(soup)
    cases: list[NCLATCase] = []
    for row in soup.find_all("tr"):
        cells = row.find_all(["th", "td"], recursive=False)
        if len(cells) < 7:
            continue
        texts = [clean(c.get_text(" ")) for c in cells]
        serial, filing_no = texts[0], texts[1]
        if not serial.isdigit() or not filing_no.isdigit():
            continue  # header row
        parties = _VERSUS_RE.split(texts[4], maxsplit=1)
        cases.append(
            NCLATCase(
                filing_no=filing_no,
                case_number=texts[2],
                case_type=texts[3],
                petitioner=parties[0],
                respondent=parties[1] if len(parties) > 1 else "",
                bench=texts[5],
                status=texts[6],
                location=location,
                orders=orders.get(filing_no, []),
            )
        )
    return cases
