"""Small text helpers shared by the portal parsers."""

from __future__ import annotations

import re
from datetime import date, datetime

_WHITESPACE_RE = re.compile(r"\s+")
_NULLISH = {"", "-", "--", "na", "n/a", "null", "none", "nil"}

#: "29th October 2018", "1st Jan 2024" - the long form eCourts uses in its Case Status block.
_LONG_DATE_RE = re.compile(r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]+),?\s+(\d{4})")

_SHORT_FORMATS = ("%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d", "%d.%m.%Y")


def clean(text: str | None) -> str:
    """Collapse all whitespace (including non-breaking spaces) to single spaces."""
    if not text:
        return ""
    return _WHITESPACE_RE.sub(" ", text.replace("\xa0", " ")).strip()


def is_nullish(text: str | None) -> bool:
    return clean(text).lower() in _NULLISH


def optional(text: str | None) -> str | None:
    """Return cleaned text, or None for the portals' many spellings of "empty"."""
    return None if is_nullish(text) else clean(text)


def parse_date(text: str | None) -> date | None:
    """Parse every date shape these portals mix; None when absent or unparseable."""
    value = clean(text)
    if value.lower() in _NULLISH:
        return None
    for fmt in _SHORT_FORMATS:
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    match = _LONG_DATE_RE.search(value)
    if match:
        day, month, year = match.groups()
        for fmt in ("%d %B %Y", "%d %b %Y"):
            try:
                return datetime.strptime(f"{day} {month} {year}", fmt).date()
            except ValueError:
                continue
    return None


def parse_flag(text: str | None) -> bool | None:
    """'Yes'/'No' -> True/False; anything else (including 'NA') -> None."""
    value = clean(text).lower()
    if value in {"yes", "y", "true"}:
        return True
    if value in {"no", "n", "false"}:
        return False
    return None
