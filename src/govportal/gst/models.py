"""Typed results for the GST client.

The portal answers with terse keys (``lgnm``, ``tradeNam``, ``sts``...). The
mapping to readable names lives here, in one place, so a renamed key is a
one-line fix.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel

from govportal.parsing import optional, parse_date, parse_flag


def _text(value: Any) -> str | None:
    return optional(str(value)) if value is not None else None


class Address(BaseModel):
    building_number: str | None = None
    building_name: str | None = None
    floor: str | None = None
    street: str | None = None
    location: str | None = None
    city: str | None = None
    district: str | None = None
    state: str | None = None
    pincode: str | None = None
    full: str | None = None
    """The portal's own one-line address (``adr``), when it sends one."""

    @classmethod
    def from_portal(cls, entry: dict[str, Any]) -> Address:
        # The split fields sit under "addr" or directly on the entry, or the
        # whole thing arrives as a single "adr" string: accept all three.
        nested = entry.get("addr")
        addr: dict[str, Any] = nested if isinstance(nested, dict) else entry
        return cls(
            building_number=_text(addr.get("bno")),
            building_name=_text(addr.get("bnm")),
            floor=_text(addr.get("flno")),
            street=_text(addr.get("st")),
            location=_text(addr.get("loc")),
            city=_text(addr.get("city")),
            district=_text(addr.get("dst")),
            state=_text(addr.get("stcd")),
            pincode=_text(addr.get("pncd")),
            full=_text(addr.get("adr") or entry.get("adr")),
        )

    def one_line(self) -> str:
        if self.full:
            return self.full
        parts = [
            self.building_number, self.building_name, self.floor, self.street,
            self.location, self.city, self.district, self.state, self.pincode,
        ]  # fmt: skip
        return ", ".join(p for p in parts if p)


_MAPPED_KEYS = {
    "gstin", "lgnm", "tradeNam", "sts", "ctb", "dty", "rgdt", "cxdt", "nba",
    "pradr", "ctj", "stj", "einvoiceStatus", "ntcrbs",
}  # fmt: skip

_CORE_BUSINESS = {"SPO": "Service Provider and Others", "MFT": "Manufacturer"}


class Taxpayer(BaseModel):
    gstin: str
    legal_name: str | None = None
    trade_name: str | None = None
    status: str | None = None
    constitution: str | None = None
    taxpayer_type: str | None = None
    registration_date: date | None = None
    cancellation_date: date | None = None
    nature_of_business: list[str] = []
    principal_address: Address | None = None
    centre_jurisdiction: str | None = None
    state_jurisdiction: str | None = None
    einvoice_enabled: bool | None = None
    core_business_activity: str | None = None
    extra: dict[str, Any] = {}
    """Portal fields we do not model yet, kept so nothing is silently dropped."""

    @classmethod
    def from_portal(cls, body: dict[str, Any]) -> Taxpayer:
        principal = body.get("pradr")
        core = _text(body.get("ntcrbs"))
        return cls(
            gstin=str(body["gstin"]),
            legal_name=_text(body.get("lgnm")),
            trade_name=_text(body.get("tradeNam")),
            status=_text(body.get("sts")),
            constitution=_text(body.get("ctb")),
            taxpayer_type=_text(body.get("dty")),
            registration_date=parse_date(body.get("rgdt")),
            cancellation_date=parse_date(body.get("cxdt")),
            nature_of_business=[str(n) for n in body.get("nba") or []],
            principal_address=Address.from_portal(principal)
            if isinstance(principal, dict)
            else None,
            centre_jurisdiction=_text(body.get("ctj")),
            state_jurisdiction=_text(body.get("stj")),
            einvoice_enabled=parse_flag(body.get("einvoiceStatus")),
            core_business_activity=_CORE_BUSINESS.get(core or "", core),
            extra={k: v for k, v in body.items() if k not in _MAPPED_KEYS},
        )

    @property
    def is_active(self) -> bool:
        return (self.status or "").lower() == "active"


class GoodsOrService(BaseModel):
    code: str
    description: str | None = None
    kind: Literal["goods", "service"]


class HSNCode(BaseModel):
    code: str
    description: str
