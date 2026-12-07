"""Turn eCourts responses into Python objects.

The portal mixes two formats:

* a JSON **envelope** around every AJAX answer (``status``, ``app_token``,
  ``errormsg`` and named HTML fragments such as ``dist_list``), and
* pre-rendered **HTML** inside that envelope: ``<option>`` lists for dropdowns
  and a full case page for a CNR search.
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from govportal.ecourts.endpoints import BASE_URL, split_complex_value
from govportal.ecourts.models import (
    Act,
    CaseDetail,
    CourtComplex,
    Hearing,
    Option,
    Order,
    Party,
)
from govportal.errors import (
    CaptchaRejected,
    InvalidRequest,
    NotFound,
    PortalError,
    UnexpectedResponse,
)
from govportal.parsing import clean, optional, parse_date

_INVALID_CAPTCHA_RE = re.compile(r"invalid\s+captcha", re.I)
_INVALID_REQUEST_RE = re.compile(r"invalid\s+request", re.I)
_NOT_FOUND_RE = re.compile(r"(not\s+exist|no\s+record|record\s+not\s+found|invalid\s+cnr)", re.I)


def _error_for(message: str) -> PortalError:
    text = clean(BeautifulSoup(message, "html.parser").get_text(" "))
    if _INVALID_CAPTCHA_RE.search(text):
        return CaptchaRejected(text)
    if _INVALID_REQUEST_RE.search(text):
        return InvalidRequest(text)
    if _NOT_FOUND_RE.search(text):
        return NotFound(text)
    return PortalError(f"eCourts error: {text}")


def parse_envelope(raw: str, *, captcha_sent: bool = False) -> dict[str, Any]:
    """Validate an AJAX response and return its JSON object.

    Raises the most specific :class:`PortalError` for the portal's error shapes:
    an ``errormsg`` field, an ``error#####...`` plain-text answer, or
    ``status: 0`` after a captcha submission.
    """
    text = (raw or "").strip().lstrip("﻿")

    if "#####" in text:  # some errors come back as "message#####..." plain text
        message = text.split("#####", 1)[0].strip()
        if message:
            raise _error_for(message)

    try:
        data = json.loads(text, strict=False)
    except json.JSONDecodeError:
        if _INVALID_REQUEST_RE.search(text[:2000]):
            raise InvalidRequest("eCourts answered 'Invalid Request'") from None
        raise UnexpectedResponse(
            f"eCourts sent a non-JSON body ({len(text)} chars): {text[:120]!r}"
        ) from None

    if not isinstance(data, dict):
        raise UnexpectedResponse(f"eCourts sent JSON that is not an object: {text[:120]!r}")

    errormsg = data.get("errormsg")
    if isinstance(errormsg, str) and errormsg.strip():
        raise _error_for(errormsg)

    if captcha_sent and data.get("status") in (0, "0"):
        raise CaptchaRejected("eCourts rejected the captcha")
    return data


def parse_options(html: str) -> list[Option]:
    """``<option value="1">Patna</option>...`` -> [Option(code="1", name="Patna"), ...]"""
    soup = BeautifulSoup(html or "", "html.parser")
    options: list[Option] = []
    for tag in soup.find_all("option"):
        value = str(tag.get("value", "")).strip()
        name = clean(tag.get_text())
        if not value or value == "0" or "select" in name.lower():
            continue  # placeholder rows such as "Select district"
        options.append(Option(code=value, name=name))
    return options


def parse_state_dropdown(home_html: str) -> list[Option]:
    soup = BeautifulSoup(home_html or "", "html.parser")
    select = soup.find("select", id="sess_state_code")
    return parse_options(str(select)) if isinstance(select, Tag) else []


def to_court_complex(option: Option) -> CourtComplex:
    code, establishments = split_complex_value(option.code)
    return CourtComplex(
        code=code, name=option.name, establishment_codes=establishments, raw_value=option.code
    )


# --- the case page ----------------------------------------------------------

_LABELS = {
    "case type": "case_type",
    "filing number": "filing_number",
    "filing date": "filing_date",
    "registration number": "registration_number",
    "registration no": "registration_number",
    "registration date": "registration_date",
    "first hearing date": "first_hearing_date",
    "next hearing date": "next_hearing_date",
    "decision date": "decision_date",
    "case status": "case_status",
    "nature of disposal": "nature_of_disposal",
    "case stage": "case_stage",
    "stage of case": "case_stage",
    "court number and judge": "court",
}
_DATE_FIELDS = {
    "filing_date",
    "registration_date",
    "first_hearing_date",
    "next_hearing_date",
    "decision_date",
}

#: Parties are numbered "1) NAME". The markup has broken </br> tags, so entries
#: can run together ("...SAMPLE4) FOURTH"); the look-behind keeps "(1)" and
#: bar numbers like "PATEL(3802)" from being treated as numbering.
_PARTY_NUMBER_RE = re.compile(r"(?<![\d(])\d{1,3}\)\s*")
_ADVOCATE_RE = re.compile(r"\badvocate\s*[-:]\s*", re.I)


def _has_class(tag: Tag, fragment: str) -> bool:
    classes = tag.get_attribute_list("class")
    return any(fragment.lower() == str(c).lower() for c in classes if c)


def _find_by_class(soup: BeautifulSoup, fragment: str) -> list[Tag]:
    return [t for t in soup.find_all(True) if isinstance(t, Tag) and _has_class(t, fragment)]


def _labelled_values(soup: BeautifulSoup) -> dict[str, str]:
    """Read label/value pairs from the case-details and case-status tables.

    Rows hold one or two pairs: <th>Label</th><td>Value</td>[<th>..</th><td>..</td>].
    """
    values: dict[str, str] = {}
    for table in _find_by_class(soup, "case_details_table") + _find_by_class(
        soup, "case_status_table"
    ):
        for row in table.find_all("tr"):
            cells = row.find_all(["th", "td"])
            for label_cell, value_cell in zip(cells[0::2], cells[1::2], strict=False):
                key = _LABELS.get(clean(label_cell.get_text(" ")).lower().rstrip(":"))
                if key and key not in values:
                    values[key] = clean(value_cell.get_text(" "))
    return values


def parse_parties(container: Tag | None) -> list[Party]:
    if container is None:
        return []
    text = container.get_text("\n").replace("\xa0", " ")
    parties: list[Party] = []
    for chunk in _PARTY_NUMBER_RE.split(text):
        chunk = clean(chunk)
        if not chunk:
            continue
        # "NAME Advocate- COUNSEL" -> ["NAME ", "COUNSEL"]; no advocate -> ["NAME"]
        parts = _ADVOCATE_RE.split(chunk, maxsplit=1)
        name = clean(parts[0])
        advocate = clean(parts[1]) if len(parts) > 1 else ""
        if name:
            parties.append(Party(name=name, advocate=advocate or None))
    return parties


def _rows(table: Tag | None) -> list[list[Tag]]:
    if table is None:
        return []
    rows: list[list[Tag]] = []
    for row in table.find_all("tr"):
        cells = [c for c in row.find_all("td") if isinstance(c, Tag)]
        if cells:  # header rows use <th> only
            rows.append(cells)
    return rows


def _first(soup: BeautifulSoup, class_fragment: str) -> Tag | None:
    found = _find_by_class(soup, class_fragment)
    return found[0] if found else None


def parse_case_detail(html: str, *, cnr: str) -> CaseDetail:
    soup = BeautifulSoup(html or "", "html.parser")
    if not _find_by_class(soup, "case_details_table"):
        message = clean(soup.get_text(" "))[:200]
        if message and _NOT_FOUND_RE.search(message):
            raise NotFound(f"No case for CNR {cnr}: {message}")
        if not message:
            raise NotFound(f"eCourts returned an empty page for CNR {cnr}")
        raise UnexpectedResponse(f"Case page for {cnr} has no case details table: {message!r}")

    values: dict[str, object] = dict(_labelled_values(soup))
    for key in _DATE_FIELDS & values.keys():
        values[key] = parse_date(str(values[key]))
    for key, value in list(values.items()):
        if isinstance(value, str):
            values[key] = optional(value)

    acts = []
    for cells in _rows(_first(soup, "acts_table")):
        if len(cells) >= 2:
            sections = [s.strip() for s in cells[1].get_text().split(",") if s.strip()]
            acts.append(Act(act=clean(cells[0].get_text(" ")), sections=sections))

    history = []
    for cells in _rows(_first(soup, "history_table")):
        if len(cells) >= 4:
            # District pages have 4 columns; High Court pages put a cause-list
            # type in front, so always read the last four.
            judge, business, hearing, purpose = cells[-4:]
            history.append(
                Hearing(
                    judge=clean(judge.get_text(" ")),
                    business_date=parse_date(business.get_text()),
                    hearing_date=parse_date(hearing.get_text()),
                    purpose=clean(purpose.get_text(" ")),
                )
            )

    orders = []
    for cells in _rows(_first(soup, "order_table")):
        if len(cells) >= 3:
            link = cells[-1].find("a")
            href = str(link.get("href", "")) if isinstance(link, Tag) else ""
            url = (
                urljoin(f"{BASE_URL}/", href)
                if href and not href.startswith(("#", "javascript"))
                else None
            )
            orders.append(
                Order(
                    number=clean(cells[0].get_text()),
                    order_date=parse_date(cells[-2].get_text()),
                    title=clean(cells[-1].get_text(" ")),
                    url=url,
                )
            )

    return CaseDetail(
        cnr=cnr,
        petitioners=parse_parties(_first(soup, "Petitioner_Advocate_table")),
        respondents=parse_parties(_first(soup, "Respondent_Advocate_table")),
        acts=acts,
        history=history,
        orders=orders,
        **values,  # type: ignore[arg-type]
    )


def find_case_html(envelope: dict[str, Any]) -> str:
    """The case page lives in ``casetype_list``; fall back to any field holding it."""
    preferred = envelope.get("casetype_list")
    if isinstance(preferred, str) and preferred.strip():
        return preferred
    for value in envelope.values():
        if isinstance(value, str) and "case_details_table" in value:
            return value
    return ""
