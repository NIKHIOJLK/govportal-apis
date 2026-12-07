"""Offline GSTIN validation and decoding.

A GSTIN is 15 characters::

    27  AAACR5055K  1  Z  7
    |   |           |  |  └ check character (mod-36, Luhn-style)
    |   |           |  └ 'Z' normally; 'D' tax deductor, 'C' tax collector
    |   |           └ registration number for this PAN in this state (1-9, then A-Z)
    |   └ PAN of the business
    └ state code

Validating the check character locally means obviously mistyped numbers never
cost a captcha or a request to the portal.
"""

from __future__ import annotations

import re

from pydantic import BaseModel

from govportal.errors import InputError

_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_SHAPE_RE = re.compile(r"^\d{2}[0-9A-Z]{13}$")
_PAN_RE = re.compile(r"^[A-Z]{5}\d{4}[A-Z]$")

STATE_CODES: dict[str, str] = {
    "01": "Jammu and Kashmir", "02": "Himachal Pradesh", "03": "Punjab",
    "04": "Chandigarh", "05": "Uttarakhand", "06": "Haryana", "07": "Delhi",
    "08": "Rajasthan", "09": "Uttar Pradesh", "10": "Bihar", "11": "Sikkim",
    "12": "Arunachal Pradesh", "13": "Nagaland", "14": "Manipur", "15": "Mizoram",
    "16": "Tripura", "17": "Meghalaya", "18": "Assam", "19": "West Bengal",
    "20": "Jharkhand", "21": "Odisha", "22": "Chhattisgarh", "23": "Madhya Pradesh",
    "24": "Gujarat", "25": "Daman and Diu (pre-2020)",
    "26": "Dadra and Nagar Haveli and Daman and Diu", "27": "Maharashtra",
    "28": "Andhra Pradesh (pre-2014)", "29": "Karnataka", "30": "Goa",
    "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu", "34": "Puducherry",
    "35": "Andaman and Nicobar Islands", "36": "Telangana", "37": "Andhra Pradesh",
    "38": "Ladakh", "97": "Other Territory", "99": "Centre / Non-resident",
}  # fmt: skip


def check_character(first14: str) -> str:
    """Compute the 15th character from the first 14.

    Each character's value (0-35) is multiplied by 1 or 2 alternately; the
    product is folded back into base 36 (quotient + remainder) and summed.
    The check character is whatever brings the sum to a multiple of 36.
    """
    total = 0
    for position, char in enumerate(first14):
        product = _ALPHABET.index(char) * (2 if position % 2 else 1)
        total += product // 36 + product % 36
    return _ALPHABET[(36 - total % 36) % 36]


class GSTINInfo(BaseModel):
    gstin: str
    state_code: str
    state: str | None
    pan: str | None
    """None for layouts that do not embed a PAN (UN bodies, non-resident OIDAR)."""
    registration_number: str
    deductor_or_collector: str | None
    """'TDS deductor' / 'TCS collector' when the 14th character is D / C."""


def normalize_gstin(value: str) -> str:
    gstin = re.sub(r"\s", "", value or "").upper()
    if not _SHAPE_RE.fullmatch(gstin):
        raise InputError(f"GSTIN must be 2 digits followed by 13 letters/digits, got {value!r}")
    expected = check_character(gstin[:14])
    if gstin[14] != expected:
        raise InputError(
            f"GSTIN {gstin} fails its check character (expected {expected!r}): probably a typo"
        )
    return gstin


def decode_gstin(value: str) -> GSTINInfo:
    gstin = normalize_gstin(value)
    pan = gstin[2:12]
    kind = {"D": "TDS deductor", "C": "TCS collector"}.get(gstin[13])
    return GSTINInfo(
        gstin=gstin,
        state_code=gstin[:2],
        state=STATE_CODES.get(gstin[:2]),
        pan=pan if _PAN_RE.fullmatch(pan) else None,
        registration_number=gstin[12],
        deductor_or_collector=kind,
    )
