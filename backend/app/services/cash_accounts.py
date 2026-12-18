"""Cash accounts, one per currency (TECHNICAL_PLAN §4.3, A1, §5.5).

Cash_c(T0) = opening balance + settled IN - settled OUT with actual_date in (opening_date, T0].
"""

import uuid
from typing import Any

from fastapi import Response
from sqlalchemy import Select, and_, case, func, select
from sqlalchemy.orm import Session

from app.core.errors import Conflict, FieldError
from app.models import CashAccount, CashFlow, Currency, User
from app.models.enums import AuditAction, CashFlowStatus, FlowDirection
from app.schemas import positions as s
from app.schemas.common import Page, csv_values
from app.services import audit
from app.services.common import (
    Context,
    apply_changes,
    apply_sort,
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

NOUN = "cash account"
FIELDS = ("name", "account_type", "opening_balance", "opening_date")


def _movement(ctx: Context) -> Any:
    """Settled flows since each account's opening date, per currency: (currency_code, movement, settled_flows)."""
    signed = case((CashFlow.direction == FlowDirection.IN, CashFlow.settled_amount), else_=-CashFlow.settled_amount)
    return (
        select(CashFlow.currency_code.label("ccy"), func.sum(signed).label("movement"), func.count().label("n"))
        .join(CashAccount, CashAccount.currency_code == CashFlow.currency_code)
        .where(
            CashFlow.status == CashFlowStatus.SETTLED,
            CashFlow.actual_date > CashAccount.opening_date,
            CashFlow.actual_date <= ctx.business_date,
        )
        .group_by(CashFlow.currency_code)
        .subquery("movement")
    )


def _query(ctx: Context) -> tuple[Select[Any], dict[str, Any]]:
    mv = _movement(ctx)
    rates = rates_table(ctx.business_date, ctx.base_currency)
    movement = func.coalesce(mv.c.movement, 0)
    current = CashAccount.opening_balance + movement
    stmt = (
        select(CashAccount, movement.label("movement"), func.coalesce(mv.c.n, 0).label("n"), rates.c.rate)
        .outerjoin(mv, mv.c.ccy == CashAccount.currency_code)
        .outerjoin(rates, rates.c.currency_code == CashAccount.currency_code)
    )
    sorters = {
        # The base currency first, then alphabetical.
        "currency_code": case((CashAccount.currency_code == ctx.base_currency, "0"), else_=CashAccount.currency_code),
        "name": func.lower(CashAccount.name),
        "account_type": CashAccount.account_type,
        "opening_date": CashAccount.opening_date,
        "current_balance": current * rates.c.rate,
    }
    return stmt, sorters


def _filtered(stmt: Select[Any], f: s.CashAccountFilters) -> Select[Any]:
    if f.q and (q := f.q.strip()):
        stmt = stmt.where(CashAccount.name.ilike(f"%{q}%") | (func.lower(CashAccount.currency_code) == q.lower()))
    if currencies := csv_values(f.currency_code):
        stmt = stmt.where(CashAccount.currency_code.in_(currencies))
    return stmt


def _item(ctx: Context, a: CashAccount, movement: Any, n: int, rate: Any) -> s.CashAccountItem:
    current = a.opening_balance + movement
    return s.CashAccountItem(
        id=a.id,
        currency_code=a.currency_code,
        name=a.name,
        account_type=a.account_type,
        opening_balance=ctx.money(a.opening_balance, a.currency_code),
        opening_date=a.opening_date,
        current_balance=ctx.money(current, a.currency_code),
        movement=ctx.money(movement, a.currency_code),
        current_balance_base=ctx.money(current * rate, ctx.base_currency) if rate is not None else None,
        settled_flows=n,
        version=a.version,
    )


def _entity(db: Session, a: CashAccount) -> s.CashAccount:
    ctx = context(db)
    stmt, _ = _query(ctx)
    _, movement, n, rate = db.execute(stmt.where(CashAccount.id == a.id)).one()
    return s.CashAccount(**(_item(ctx, a, movement, n, rate).model_dump() | audited_names(db, a)), is_synthetic=a.is_synthetic)


def list_accounts(db: Session, f: s.CashAccountFilters) -> Page[s.CashAccountItem]:
    ctx = context(db)
    stmt, sorters = _query(ctx)
    page = paginate(db, apply_sort(_filtered(stmt, f), f.sort, sorters, "currency_code", CashAccount.id), f.page, f.page_size)
    return Page(items=[_item(ctx, *row) for row in page.rows], total=page.total, page=page.page, page_size=page.page_size)


def get_account(db: Session, id: uuid.UUID) -> s.CashAccount:
    return _entity(db, get_or_404(db, CashAccount, id, NOUN))


def _validate(db: Session, ctx: Context, currency_code: str, t: dict[str, Any]) -> None:
    errors: list[FieldError] = []
    currency = db.get(Currency, currency_code)
    if currency is None:
        errors.append(FieldError(field="currency_code", message="choose a currency"))
    elif decimal_places(t["opening_balance"]) > currency.minor_units:
        errors.append(FieldError(field="opening_balance", message=f"use at most {currency.minor_units} decimal places for {currency.code}"))
    if t["opening_date"] > ctx.business_date:
        errors.append(FieldError(field="opening_date", message=f"must be on or before the business date ({ctx.business_date:%d %b %Y})"))
    raise_if(errors)


def create(db: Session, body: s.CashAccountInput, actor: User) -> s.CashAccount:
    _validate(db, context(db), body.currency_code, body.model_dump())
    if db.scalar(select(CashAccount.id).where(CashAccount.currency_code == body.currency_code)):
        message = f"{body.currency_code} already has a cash account"
        raise Conflict(message, slug="duplicate", title="Already exists", errors=[FieldError(field="currency_code", message=message)])
    row = CashAccount(**body.model_dump(), created_by=actor.id, updated_by=actor.id)
    db.add(row)
    db.flush()
    audit.record(db, actor=actor, action=AuditAction.CREATE, entity_type=NOUN, entity_id=row.id, summary=f"Created {row.name}")
    db.commit()
    return _entity(db, row)


def update(db: Session, id: uuid.UUID, patch: s.CashAccountPatch, actor: User) -> s.CashAccount:
    row = get_or_404(db, CashAccount, id, NOUN)
    check_version(db, row, patch.version, NOUN)
    merged = {k: getattr(row, k) for k in FIELDS} | patch.model_dump(exclude={"version"}, exclude_unset=True)
    _validate(db, context(db), row.currency_code, merged)
    apply_changes(db, row, merged, actor, NOUN, merged["name"])
    return _entity(db, row)


def delete(db: Session, id: uuid.UUID, version: int, actor: User) -> None:
    row = get_or_404(db, CashAccount, id, NOUN)
    check_version(db, row, version, NOUN)
    anchored = db.scalar(
        select(func.count()).where(
            and_(
                CashFlow.currency_code == row.currency_code,
                CashFlow.status == CashFlowStatus.SETTLED,
                CashFlow.actual_date > row.opening_date,
            )
        )
    )
    if anchored:
        raise Conflict(
            f"{anchored} settled {row.currency_code} cash flows are anchored to this account's opening balance. "
            f"Deleting it would drop {row.currency_code} cash from opening liquidity; correct the opening balance instead.",
            slug="in-use",
            title="Still in use",
        )
    name = row.name
    db.delete(row)
    audit.record(db, actor=actor, action=AuditAction.DELETE, entity_type=NOUN, entity_id=id, summary=f"Deleted {name}")
    db.commit()


def export_csv(db: Session, f: s.CashAccountFilters, actor: User) -> Response:
    ctx = context(db)
    stmt, sorters = _query(ctx)
    items = [_item(ctx, *row) for row in db.execute(apply_sort(_filtered(stmt, f), f.sort, sorters, "currency_code", CashAccount.id)).all()]
    response, count = csv_response(
        f"cash_accounts_{ctx.business_date}.csv",
        ["id", "currency_code", "name", "account_type", "opening_balance", "opening_date", "current_balance"],
        ([i.id, i.currency_code, i.name, i.account_type.value, i.opening_balance, i.opening_date, i.current_balance] for i in items),
    )
    audit.record(
        db, actor=actor, action=AuditAction.EXPORT, entity_type=NOUN, entity_id=None, summary=f"Exported {count} cash accounts (CSV)"
    )
    db.commit()
    return response
