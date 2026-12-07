"""Typed results for the NCLAT client."""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, computed_field

from govportal.parsing import parse_date

#: Order types the display board uses for judgments (as opposed to daily orders).
JUDGMENT_ORDER_TYPES = frozenset({"J", "JC"})


class OrderRef(BaseModel):
    """What the portal needs to serve one order PDF."""

    filing_no: str
    order_date: str
    """Exactly as the portal sent it; it must be echoed back unchanged."""
    order_type: str

    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_judgment(self) -> bool:
        return self.order_type.upper() in JUDGMENT_ORDER_TYPES


class NCLATCase(BaseModel):
    filing_no: str
    case_number: str
    case_type: str
    petitioner: str
    respondent: str
    bench: str
    status: str
    location: str
    orders: list[OrderRef] = []

    @property
    def latest_order_date(self) -> date | None:
        dates = [d for o in self.orders if (d := parse_date(o.order_date))]
        return max(dates) if dates else None
