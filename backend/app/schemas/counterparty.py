"""Counterparty bodies. Shapes match frontend/src/api/counterparties.ts."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.enums import CounterpartyType, CreditRating, RiskBand
from app.schemas.common import Audited, ListParams


class CounterpartyFilters(ListParams):
    q: str | None = None
    id: uuid.UUID | None = None
    counterparty_type: str | None = None
    country_code: str | None = None
    risk_classification: str | None = None
    model_band: str | None = None
    status: Literal["active", "inactive", "all"] = "active"
    disagreement: bool = False


class Assessment(BaseModel):
    band: RiskBand
    score: int
    as_of: date


class CounterpartyExposure(BaseModel):
    """Base-currency equivalents. Funding: borrowed principal plus utilised funding. Credit: lent principal plus securities issued."""

    funding: Decimal
    credit: Decimal
    currency: str


class CounterpartyItem(BaseModel):
    id: uuid.UUID
    name: str
    counterparty_type: CounterpartyType
    country_code: str
    credit_rating: CreditRating
    risk_classification: RiskBand
    is_active: bool
    #: The model's latest risk assessment. Always null until the scoring model exists (Phase 6).
    latest_assessment: Assessment | None
    exposure: CounterpartyExposure
    open_deals: int
    updated_at: datetime
    version: int


class Counterparty(Audited):
    id: uuid.UUID
    name: str
    counterparty_type: CounterpartyType
    country_code: str
    credit_rating: CreditRating
    risk_classification: RiskBand
    is_active: bool
    is_synthetic: bool


class PaymentBehaviour(BaseModel):
    window_days: int
    settled: int
    on_time_rate: Decimal = Field(description="Fraction of settled flows that arrived on or before their expected date")
    avg_delay_days: Decimal
    failed: int


class CounterpartySummary(BaseModel):
    counterparty_id: uuid.UUID
    as_of: date
    exposure: CounterpartyExposure
    open_deals: int
    cash_flows: int
    payment_behaviour: PaymentBehaviour
    latest_assessment: Assessment | None


class RatingHistoryItem(BaseModel):
    credit_rating: CreditRating
    effective_date: date


class _Fields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @field_validator("name", mode="before", check_fields=False)
    @classmethod
    def _strip(cls, v: str | None) -> str | None:
        return v.strip() if isinstance(v, str) else v


class CounterpartyInput(_Fields):
    name: str = Field(min_length=2, max_length=120)
    counterparty_type: CounterpartyType
    country_code: str = Field(min_length=2, max_length=2)
    credit_rating: CreditRating
    risk_classification: RiskBand
    is_active: bool = True


class CounterpartyPatch(_Fields):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    counterparty_type: CounterpartyType | None = None
    country_code: str | None = Field(default=None, min_length=2, max_length=2)
    credit_rating: CreditRating | None = None
    risk_classification: RiskBand | None = None
    is_active: bool | None = None
    version: int
