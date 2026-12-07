"""Typed results for the eCourts client."""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, computed_field


class Option(BaseModel):
    """One entry of a portal dropdown (state, district, ...)."""

    code: str
    name: str


class CourtComplex(Option):
    establishment_codes: list[str] = []
    raw_value: str
    """The dropdown value exactly as the portal sent it, e.g. ``1260008@5,6,7@N``."""


class Party(BaseModel):
    name: str
    advocate: str | None = None


class Act(BaseModel):
    act: str
    sections: list[str] = []


class Hearing(BaseModel):
    judge: str
    business_date: date | None = None
    hearing_date: date | None = None
    purpose: str = ""


class Order(BaseModel):
    number: str
    order_date: date | None = None
    title: str = ""
    url: str | None = None


class CaseDetail(BaseModel):
    cnr: str
    case_type: str | None = None
    filing_number: str | None = None
    filing_date: date | None = None
    registration_number: str | None = None
    registration_date: date | None = None
    first_hearing_date: date | None = None
    next_hearing_date: date | None = None
    decision_date: date | None = None
    case_status: str | None = None
    nature_of_disposal: str | None = None
    case_stage: str | None = None
    court: str | None = None
    petitioners: list[Party] = []
    respondents: list[Party] = []
    acts: list[Act] = []
    history: list[Hearing] = []
    orders: list[Order] = []

    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_disposed(self) -> bool:
        return self.decision_date is not None or "disposed" in (self.case_status or "").lower()
