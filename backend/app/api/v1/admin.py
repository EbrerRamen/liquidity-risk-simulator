"""FX rates, users, the audit log and reference lists (TECHNICAL_PLAN §4.3)."""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, status
from sqlalchemy import select

from app.api.deps import AdminUser, AnalystUser, CurrentUser, DbSession
from app.models import Country, Currency
from app.schemas import admin as s
from app.schemas.common import Page
from app.services import audit_log, fx, users

# ---------- reference ----------

reference_router = APIRouter(tags=["reference"])


@reference_router.get("/currencies")
def currencies(_: CurrentUser, db: DbSession) -> list[s.CurrencyOut]:
    return [
        s.CurrencyOut(code=c.code, name=c.name, minor_units=c.minor_units, day_count=c.day_count)
        for c in db.scalars(select(Currency).order_by(Currency.code))
    ]


@reference_router.get("/countries")
def countries(_: CurrentUser, db: DbSession) -> list[s.CountryOut]:
    return [s.CountryOut(code=c.code, name=c.name, risk_tier=c.risk_tier) for c in db.scalars(select(Country).order_by(Country.name))]


# ---------- FX rates ----------

fx_router = APIRouter(prefix="/fx-rates", tags=["fx rates"])


@fx_router.get("")
def history(
    _: CurrentUser,
    db: DbSession,
    currency_code: Annotated[str, Query(min_length=3, max_length=3)],
    from_: Annotated[date | None, Query(alias="from")] = None,
    to: date | None = None,
) -> list[s.FxHistoryPoint]:
    """Rate history for one currency, newest first."""
    return fx.history(db, currency_code, from_, to)


@fx_router.get("/latest")
def latest(_: CurrentUser, db: DbSession, as_of: date | None = None) -> list[s.FxLatest]:
    """Each currency's latest rate on or before `as_of` (default: the business date), with recent change and trend."""
    return fx.latest(db, as_of)


@fx_router.post("", status_code=status.HTTP_201_CREATED)
def create_rate(body: s.FxRateInput, user: AnalystUser, db: DbSession) -> s.FxHistoryPoint:
    """Record a manual rate. An existing rate for the same day is replaced only with `replace: true`."""
    return fx.create(db, body, user)


@fx_router.delete("/{id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_rate(id: int, user: AdminUser, db: DbSession) -> None:
    """Manual rates only: generated history is immutable."""
    fx.delete(db, id, user)


# ---------- users ----------

users_router = APIRouter(prefix="/users", tags=["users"])


@users_router.get("")
def list_users(_: AdminUser, db: DbSession, filters: Annotated[s.UserFilters, Query()]) -> Page[s.UserItem]:
    return users.list_users(db, filters)


@users_router.post("", status_code=status.HTTP_201_CREATED)
def create_user(body: s.UserCreate, user: AdminUser, db: DbSession) -> s.UserOut:
    return users.create(db, body, user)


@users_router.get("/{id}")
def get_user(id: uuid.UUID, _: AdminUser, db: DbSession) -> s.UserOut:
    return users.get_user(db, id)


@users_router.patch("/{id}")
def update_user(id: uuid.UUID, patch: s.UserPatch, user: AdminUser, db: DbSession) -> s.UserOut:
    """Name, role and activation. Users are never deleted: the audit trail names them."""
    return users.update_user(db, id, patch, user)


# ---------- audit log ----------

audit_router = APIRouter(prefix="/audit-logs", tags=["audit log"])


@audit_router.get("")
def list_audit(_: AdminUser, db: DbSession, filters: Annotated[s.AuditFilters, Query()]) -> s.AuditPage:
    """Every change, sign-in and export, newest first."""
    return audit_log.list_entries(db, filters)
