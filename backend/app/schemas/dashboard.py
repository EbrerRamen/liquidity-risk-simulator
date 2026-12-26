"""Dashboard responses (TECHNICAL_PLAN §4.3, §5). Amounts are in `currency`: the base for ALL, else that currency."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from app.models.enums import CounterpartyType, DealDirection, DealType, RiskBand

Granularity = Literal["day", "week"]


class Breakdown(BaseModel):
    cash: Decimal
    securities: Decimal
    facilities: Decimal = Field(description="Committed line headroom; zero unless facilities are included (§5.5)")


class Maturities(BaseModel):
    count: int
    borrow: Decimal = Field(description="Principal repaid")
    lend: Decimal = Field(description="Principal received")


class Survival(BaseModel):
    """Against the minimum buffer, which is set on the consolidated position only (§5.8)."""

    min_buffer: Decimal
    survival_days: int | None = Field(description="Days before the first breach; null when the horizon holds")
    first_breach_date: date | None
    min_available_liquidity: Decimal
    min_date: date
    funding_requirement: Decimal


class HighRisk(BaseModel):
    count: int = Field(description="Latest model band HIGH or CRITICAL, else the analyst classification (A13)")
    total: int = Field(description="Active counterparties")
    assessed: int = Field(description="How many have a model assessment; zero until Phase 6")
    disagreements: int


class Memo(BaseModel):
    count: int
    amount: Decimal


class Kpis(BaseModel):
    as_of: date
    horizon_days: int
    currency: str
    consolidated: bool
    facilities_included: bool
    available_liquidity: Decimal = Field(description="L0 at the end of the business date (§5.5)")
    available_liquidity_previous: Decimal = Field(
        description="L0 at the previous business day: cash rebuilt from settled flows, securities at today's values"
    )
    opening_breakdown: Breakdown
    expected_inflows: Decimal
    expected_outflows: Decimal
    net_cash_flow: Decimal
    maturities: Maturities
    slci_30d: Decimal | None = Field(description="§5.9; null when there are no net outflows in 30 days")
    slci_30d_previous: Decimal | None = Field(description="Not tracked yet: flow statuses have no history")
    survival: Survival | None = Field(description="Consolidated view only")
    high_risk_counterparties: HighRisk
    active_scenarios: int | None = Field(description="Null until stress testing exists (Phase 5)")
    overdue_inflows: Memo = Field(description="Excluded from projections (§5.4)")


class ProjectionPoint(BaseModel):
    date: date
    inflows: Decimal
    outflows: Decimal
    net: Decimal
    available_liquidity: Decimal


class LowPoint(BaseModel):
    date: date
    value: Decimal


class Projection(BaseModel):
    currency: str
    opening_liquidity: Decimal
    min_buffer: Decimal | None
    first_breach_date: date | None
    min: LowPoint
    series: list[ProjectionPoint]


class CashPoint(BaseModel):
    date: date
    cash: Decimal


class CashHistory(BaseModel):
    """Cash only (§5.12). The consolidated series converts each day at that day's rate, so it includes FX translation."""

    currency: str
    series: list[CashPoint]


class FlowBucket(BaseModel):
    start: date
    end: date
    kind: Literal["actual", "projected"]
    inflows: Decimal
    outflows: Decimal
    net: Decimal


class Flows(BaseModel):
    currency: str
    granularity: Granularity
    buckets: list[FlowBucket]


class MaturityBucket(BaseModel):
    bucket: str
    from_day: int
    to_day: int
    lend: Decimal
    borrow: Decimal
    lend_count: int
    borrow_count: int


class MaturitySchedule(BaseModel):
    currency: str
    buckets: list[MaturityBucket]


class CurrencyShare(BaseModel):
    currency: str
    amount: Decimal = Field(
        description="L0,c: cash, haircut-adjusted securities and (if included) committed line headroom, in the currency"
    )
    amount_base: Decimal | None = Field(description="Null while the currency has no FX rate")
    share: Decimal | None


class CurrencyDistribution(BaseModel):
    base_currency: str
    total: Decimal
    items: list[CurrencyShare]


class ConcentrationItem(BaseModel):
    counterparty_id: uuid.UUID
    name: str
    type: CounterpartyType
    exposure: Decimal
    share: Decimal
    band: RiskBand


class Others(BaseModel):
    count: int
    exposure: Decimal
    share: Decimal


class Concentration(BaseModel):
    basis: Literal["funding", "credit"]
    currency: str
    total: Decimal
    hhi: Decimal | None = Field(description="Null when nobody has exposure on this basis")
    effective_n: Decimal | None
    top_share_1: Decimal | None
    top_share_5: Decimal | None
    single_name_limit: Decimal
    items: list[ConcentrationItem]
    others: Others


class BandCounts(BaseModel):
    LOW: int = 0
    MEDIUM: int = 0
    HIGH: int = 0
    CRITICAL: int = 0


class AnomalyCount(BaseModel):
    type: str
    label: str
    open: int
    total: int


class RiskDistribution(BaseModel):
    total: int
    assessed: int = Field(description="Counterparties with a model assessment; zero until Phase 6")
    model: BandCounts
    analyst: BandCounts
    disagreements: int
    anomalies: list[AnomalyCount] = Field(description="Detected anomalies by type; empty until Phase 6")


class UpcomingMaturity(BaseModel):
    deal_id: uuid.UUID
    reference: str
    counterparty: str
    counterparty_band: RiskBand
    deal_type: DealType
    direction: DealDirection
    currency: str
    principal: Decimal
    principal_base: Decimal | None
    rate: Decimal
    maturity_date: date


class UpcomingMaturities(BaseModel):
    total: int
    items: list[UpcomingMaturity]


class FindingLink(BaseModel):
    label: str
    to: str


class Finding(BaseModel):
    id: str
    severity: Literal["critical", "warning", "info"]
    title: str
    detail: str
    link: FindingLink
