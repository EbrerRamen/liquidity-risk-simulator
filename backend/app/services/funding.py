"""Funding sources: deposit pools and facilities (TECHNICAL_PLAN §4.3, A3, §5.5, §5.10)."""

import uuid
from decimal import Decimal
from typing import Any, Literal

from fastapi import Response
from sqlalchemy import Select, case, func, select
from sqlalchemy.orm import Session

from app.core.errors import FieldError
from app.models import Counterparty, Currency, FundingSource, User
from app.models.enums import AuditAction, FundingType
from app.schemas import positions as s
from app.schemas.common import Page, csv_uuids, csv_values
from app.services import audit
from app.services.common import (
    Context,
    apply_changes,
    apply_sort,
    assert_unique,
    audited_names,
    check_version,
    context,
    csv_response,
    decimal_places,
    get_or_404,
    paginate,
    raise_if,
    rates_table,
)

NOUN = "funding source"
DEPOSIT_POOLS = (FundingType.RETAIL_DEPOSITS, FundingType.CORPORATE_DEPOSITS)
#: Facilities a single provider grants: they need a counterparty.
LINES = (FundingType.COMMITTED_LINE, FundingType.UNCOMMITTED_LINE, FundingType.REPO_FACILITY)
FIELDS = ("name", "funding_type", "currency_code", "counterparty_id", "available_amount", "utilized_amount", "maturity_date")


Treatment = Literal["FUNDING", "HEADROOM_IF_INCLUDED", "MEMO"]


def treatment(t: FundingType) -> Treatment:
    if t in DEPOSIT_POOLS:
        return "FUNDING"
    return "HEADROOM_IF_INCLUDED" if t is FundingType.COMMITTED_LINE else "MEMO"


def _query(ctx: Context) -> tuple[Any, dict[str, Any]]:  # (Select of row and joined names, sorters)
    rates = rates_table(ctx.business_date, ctx.base_currency)
    stmt = (
        select(FundingSource, Counterparty.name)
        .outerjoin(Counterparty, Counterparty.id == FundingSource.counterparty_id)
        .outerjoin(rates, rates.c.currency_code == FundingSource.currency_code)
    )
    headroom = case(
        (FundingSource.funding_type.in_(DEPOSIT_POOLS), None), else_=FundingSource.available_amount - FundingSource.utilized_amount
    )
    sorters: dict[str, Any] = {
        "name": func.lower(FundingSource.name),
        "funding_type": case({t: i for i, t in enumerate(FundingType)}, value=FundingSource.funding_type),
        "currency_code": FundingSource.currency_code,
        "available_amount": FundingSource.available_amount * rates.c.rate,
        "utilized_amount": FundingSource.utilized_amount * rates.c.rate,
        "headroom": headroom * rates.c.rate,
        "maturity_date": FundingSource.maturity_date,
    }
    return stmt, sorters


def _filtered(stmt: Select[Any], f: s.FundingFilters) -> Select[Any]:
    if f.q and (q := f.q.strip()):
        stmt = stmt.where(FundingSource.name.ilike(f"%{q}%") | Counterparty.name.ilike(f"%{q}%"))
    if types := csv_values(f.funding_type):
        stmt = stmt.where(FundingSource.funding_type.in_(types))
    if currencies := csv_values(f.currency_code):
        stmt = stmt.where(FundingSource.currency_code.in_(currencies))
    if f.counterparty_id:
        stmt = stmt.where(FundingSource.counterparty_id.in_(csv_uuids(f.counterparty_id)))
    return stmt


def _item(ctx: Context, r: FundingSource, counterparty_name: str | None) -> s.FundingItem:
    line = r.funding_type not in DEPOSIT_POOLS
    return s.FundingItem(
        id=r.id,
        name=r.name,
        funding_type=r.funding_type,
        currency_code=r.currency_code,
        counterparty_id=r.counterparty_id,
        counterparty_name=counterparty_name,
        available_amount=ctx.money(r.available_amount, r.currency_code),
        utilized_amount=ctx.money(r.utilized_amount, r.currency_code),
        headroom=ctx.money(r.available_amount - r.utilized_amount, r.currency_code) if line else None,
        utilization=(r.utilized_amount / r.available_amount).quantize(Decimal("0.0001")) if line and r.available_amount > 0 else None,
        maturity_date=r.maturity_date,
        liquidity_treatment=treatment(r.funding_type),
        version=r.version,
    )


def _entity(db: Session, r: FundingSource) -> s.FundingSource:
    name = db.scalar(select(Counterparty.name).where(Counterparty.id == r.counterparty_id)) if r.counterparty_id else None
    item = _item(context(db), r, name).model_dump()
    return s.FundingSource(**(item | audited_names(db, r)), is_synthetic=r.is_synthetic)


def list_sources(db: Session, f: s.FundingFilters) -> Page[s.FundingItem]:
    ctx = context(db)
    stmt, sorters = _query(ctx)
    page = paginate(db, apply_sort(_filtered(stmt, f), f.sort, sorters, "funding_type,name", FundingSource.id), f.page, f.page_size)
    return Page(items=[_item(ctx, *row) for row in page.rows], total=page.total, page=page.page, page_size=page.page_size)


def get_source(db: Session, id: uuid.UUID) -> s.FundingSource:
    return _entity(db, get_or_404(db, FundingSource, id, NOUN))


def summary(db: Session, f: s.FundingFilters) -> s.FundingSummary:
    """Funding mix in the base currency (§5.10 funding dependency)."""
    ctx = context(db)
    stmt, _ = _query(ctx)
    rates = rates_table(ctx.business_date, ctx.base_currency)
    sub = _filtered(stmt, f).with_only_columns(FundingSource.id).subquery()
    deposit = FundingSource.funding_type.in_(DEPOSIT_POOLS)
    used = FundingSource.utilized_amount * rates.c.rate
    room = (FundingSource.available_amount - FundingSource.utilized_amount) * rates.c.rate
    deposits, drawn, committed, memo, n = db.execute(
        select(
            func.coalesce(func.sum(used).filter(deposit), 0),
            func.coalesce(func.sum(used).filter(~deposit), 0),
            func.coalesce(func.sum(room).filter(FundingSource.funding_type == FundingType.COMMITTED_LINE), 0),
            func.coalesce(func.sum(room).filter(~deposit, FundingSource.funding_type != FundingType.COMMITTED_LINE), 0),
            func.count(),
        )
        .select_from(FundingSource)
        .join(sub, sub.c.id == FundingSource.id)
        .outerjoin(rates, rates.c.currency_code == FundingSource.currency_code)
    ).one()
    total = deposits + drawn

    def money(v: Decimal) -> Decimal:
        return ctx.money(v, ctx.base_currency)

    return s.FundingSummary(
        base_currency=ctx.base_currency,
        total_funding=money(total),
        deposits=money(deposits),
        drawn_lines=money(drawn),
        deposit_share=(deposits / total).quantize(Decimal("0.0001")) if total else Decimal(0),
        committed_headroom=money(committed),
        memo_capacity=money(memo),
        sources=n,
    )


def _normalised(terms: dict[str, Any]) -> dict[str, Any]:
    """Deposit pools: available = utilised = balance, and no single provider (A3)."""
    if terms["funding_type"] in DEPOSIT_POOLS:
        return terms | {"counterparty_id": None, "utilized_amount": terms["available_amount"]}
    return terms


def _validate(db: Session, ctx: Context, t: dict[str, Any], except_id: uuid.UUID | None) -> None:
    errors: list[FieldError] = []
    currency = db.get(Currency, t["currency_code"])
    if currency is None:
        errors.append(FieldError(field="currency_code", message="choose a currency"))
    else:
        for field in ("available_amount", "utilized_amount"):
            if decimal_places(t[field]) > currency.minor_units:
                errors.append(FieldError(field=field, message=f"use at most {currency.minor_units} decimal places for {currency.code}"))
    if t["funding_type"] not in DEPOSIT_POOLS and t["utilized_amount"] > t["available_amount"]:
        errors.append(FieldError(field="utilized_amount", message="can't exceed the limit"))
    if t["funding_type"] in LINES and not t["counterparty_id"]:
        errors.append(FieldError(field="counterparty_id", message="choose the provider of this line"))
    if t["counterparty_id"] and db.get(Counterparty, t["counterparty_id"]) is None:
        errors.append(FieldError(field="counterparty_id", message="unknown counterparty"))
    if t["maturity_date"] and t["maturity_date"] <= ctx.business_date:
        errors.append(FieldError(field="maturity_date", message="must be after the business date"))
    raise_if(errors)
    assert_unique(db, FundingSource.name, t["name"], except_id, "name", "A funding source with this name already exists")


def create(db: Session, body: s.FundingInput, actor: User) -> s.FundingSource:
    terms = _normalised(body.model_dump())
    _validate(db, context(db), terms, None)
    row = FundingSource(**terms, created_by=actor.id, updated_by=actor.id)
    db.add(row)
    db.flush()
    audit.record(db, actor=actor, action=AuditAction.CREATE, entity_type=NOUN, entity_id=row.id, summary=f"Created {row.name}")
    db.commit()
    return _entity(db, row)


def update(db: Session, id: uuid.UUID, patch: s.FundingPatch, actor: User) -> s.FundingSource:
    row = get_or_404(db, FundingSource, id, NOUN)
    check_version(db, row, patch.version, NOUN)
    merged = _normalised({k: getattr(row, k) for k in FIELDS} | patch.model_dump(exclude={"version"}, exclude_unset=True))
    _validate(db, context(db), merged, row.id)
    apply_changes(db, row, merged, actor, NOUN, merged["name"])
    return _entity(db, row)


def delete(db: Session, id: uuid.UUID, version: int, actor: User) -> None:
    row = get_or_404(db, FundingSource, id, NOUN)
    check_version(db, row, version, NOUN)
    name = row.name
    db.delete(row)
    audit.record(db, actor=actor, action=AuditAction.DELETE, entity_type=NOUN, entity_id=id, summary=f"Deleted {name}")
    db.commit()


def export_csv(db: Session, f: s.FundingFilters, actor: User) -> Response:
    ctx = context(db)
    stmt, sorters = _query(ctx)
    items = [
        _item(ctx, *row) for row in db.execute(apply_sort(_filtered(stmt, f), f.sort, sorters, "funding_type,name", FundingSource.id)).all()
    ]
    response, count = csv_response(
        f"funding_sources_{ctx.business_date}.csv",
        ["id", "name", "funding_type", "currency_code", "counterparty", "available_amount", "utilized_amount", "headroom", "maturity_date"],
        (
            [
                i.id,
                i.name,
                i.funding_type.value,
                i.currency_code,
                i.counterparty_name,
                i.available_amount,
                i.utilized_amount,
                i.headroom,
                i.maturity_date,
            ]
            for i in items
        ),
    )
    audit.record(
        db, actor=actor, action=AuditAction.EXPORT, entity_type=NOUN, entity_id=None, summary=f"Exported {count} funding sources (CSV)"
    )
    db.commit()
    return response
