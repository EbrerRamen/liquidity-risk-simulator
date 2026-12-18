"""Money-market deal bodies. Shapes match frontend/src/api/deals.ts."""

import datetime as dt
import uuid
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import DayCount, DealDirection, DealStatus, DealType, FlowDirection, InterestFrequency
from app.schemas.common import Audited, ListParams


class DealFilters(ListParams):
    q: str | None = None
    scope: Literal["live", "closed", "all"] = Field(
        default="live", description="live = pending or settled; closed = matured, cancelled or failed"
    )
    counterparty_id: str | None = None
    currency_code: str | None = None
    deal_type: str | None = None
    direction: str | None = None
    settlement_status: str | None = None
    maturity_from: date | None = None
    maturity_to: date | None = None
    value_from: date | None = None
    value_to: date | None = None


class DealItem(BaseModel):
    id: uuid.UUID
    deal_reference: str
    counterparty_id: uuid.UUID
    counterparty_name: str
    currency_code: str
    deal_type: DealType
    direction: DealDirection
    principal: Decimal
    interest_rate: Decimal
    day_count: DayCount
    deal_date: date
    value_date: date
    maturity_date: date
    interest_frequency: InterestFrequency
    settlement_status: DealStatus
    #: True once any cash flow has settled: the terms can no longer change (C10).
    locked: bool
    version: int


class FlowCounts(BaseModel):
    total: int
    settled: int
    projected: int


class Deal(DealItem, Audited):
    tenor_days: int
    net_interest: Decimal = Field(description="Net interest from our side: positive = received")
    principal_base: Decimal | None = Field(description="Base-currency equivalent; null until the currency has an FX rate")
    flows: FlowCounts
    is_synthetic: bool


class DealInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    counterparty_id: uuid.UUID
    currency_code: str = Field(min_length=3, max_length=3)
    deal_type: DealType
    direction: DealDirection
    principal: Decimal = Field(gt=0, max_digits=20, decimal_places=4)
    interest_rate: Decimal = Field(
        ge=Decimal("-0.10"), le=Decimal(1), decimal_places=8, description="Annual rate as a fraction: 0.0525 = 5.25%"
    )
    day_count: DayCount
    deal_date: date
    value_date: date
    maturity_date: date
    interest_frequency: InterestFrequency


class DealPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    counterparty_id: uuid.UUID | None = None
    currency_code: str | None = Field(default=None, min_length=3, max_length=3)
    deal_type: DealType | None = None
    direction: DealDirection | None = None
    principal: Decimal | None = Field(default=None, gt=0, max_digits=20, decimal_places=4)
    interest_rate: Decimal | None = Field(default=None, ge=Decimal("-0.10"), le=Decimal(1), decimal_places=8)
    day_count: DayCount | None = None
    deal_date: date | None = None
    value_date: date | None = None
    maturity_date: date | None = None
    interest_frequency: InterestFrequency | None = None
    version: int


class SchedulePeriod(BaseModel):
    start: date
    end: date
    days: int


class ScheduleFlow(BaseModel):
    kind: Literal["PRINCIPAL", "INTEREST"]
    direction: FlowDirection
    amount: Decimal
    date: dt.date
    unadjusted_date: dt.date | None
    period: SchedulePeriod | None


class SchedulePreview(BaseModel):
    flows: list[ScheduleFlow]
    tenor_days: int
    net_interest: Decimal
    periods: int
    currency_code: str
    day_count: DayCount


class NextMaturity(BaseModel):
    deal_id: uuid.UUID
    reference: str
    date: date


class DealSummary(BaseModel):
    base_currency: str
    live: int
    borrowed: Decimal
    lent: Decimal
    maturing_30d: int
    next_maturity: NextMaturity | None
