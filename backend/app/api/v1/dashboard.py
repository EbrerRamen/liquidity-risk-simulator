"""Dashboard v1 (TECHNICAL_PLAN §4.3, M3.4). Everyone reads.

T0 is the business date (no `as_of` yet: flow statuses have no history to replay).
`currency` is ALL (consolidated, in the base currency) or a currency code (that
currency's own position, in its own units).
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Query

from app.api.deps import CurrentUser, DbSession
from app.schemas import dashboard as s
from app.services import dashboard

router = APIRouter(prefix="/dashboard", tags=["dashboard"])

Currency = Annotated[str, Query(pattern=r"^(ALL|[A-Za-z]{3})$", description="ALL, or a currency code")]
Horizon = Annotated[int, Query(ge=1, le=365, description="Days after T0")]
Lookback = Annotated[int, Query(ge=1, le=365, description="Days up to and including T0")]


@router.get("/kpis")
def kpis(_: CurrentUser, db: DbSession, horizon_days: Horizon = 30, currency: Currency = "ALL") -> s.Kpis:
    return dashboard.kpis(db, currency, horizon_days)


@router.get("/cash-flow-projection")
def projection(_: CurrentUser, db: DbSession, horizon_days: Horizon = 30, currency: Currency = "ALL") -> s.Projection:
    return dashboard.projection(db, currency, horizon_days)


@router.get("/liquidity-history")
def liquidity_history(_: CurrentUser, db: DbSession, lookback_days: Lookback = 90, currency: Currency = "ALL") -> s.CashHistory:
    return dashboard.cash_history(db, currency, lookback_days)


@router.get("/inflows-outflows")
def inflows_outflows(
    _: CurrentUser,
    db: DbSession,
    horizon_days: Horizon = 30,
    lookback_days: Lookback = 90,
    currency: Currency = "ALL",
    granularity: Annotated[s.Granularity | None, Query(description="Default: weekly once lookback + horizon exceeds 75 days")] = None,
) -> s.Flows:
    return dashboard.flows(db, currency, horizon_days, lookback_days, granularity)


@router.get("/maturity-schedule")
def maturity_schedule(_: CurrentUser, db: DbSession, horizon_days: Horizon = 30, currency: Currency = "ALL") -> s.MaturitySchedule:
    return dashboard.maturity_schedule(db, currency, horizon_days)


@router.get("/currency-distribution")
def currency_distribution(_: CurrentUser, db: DbSession) -> s.CurrencyDistribution:
    return dashboard.currency_distribution(db)


@router.get("/counterparty-concentration")
def concentration(
    _: CurrentUser,
    db: DbSession,
    basis: Literal["funding", "credit"] = "funding",
    top: Annotated[int, Query(ge=1, le=50)] = 10,
) -> s.Concentration:
    return dashboard.concentration(db, basis, top)


@router.get("/risk-distribution")
def risk_distribution(_: CurrentUser, db: DbSession) -> s.RiskDistribution:
    return dashboard.risk_distribution(db)


@router.get("/upcoming-maturities")
def upcoming_maturities(
    _: CurrentUser,
    db: DbSession,
    horizon_days: Horizon = 30,
    currency: Currency = "ALL",
    limit: Annotated[int, Query(ge=1, le=50)] = 8,
) -> s.UpcomingMaturities:
    return dashboard.upcoming_maturities(db, currency, horizon_days, limit)


@router.get("/findings")
def findings(_: CurrentUser, db: DbSession, horizon_days: Horizon = 30, currency: Currency = "ALL") -> list[s.Finding]:
    return dashboard.findings(db, currency, horizon_days)
