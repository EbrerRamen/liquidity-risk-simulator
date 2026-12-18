"""Money-market deals (TECHNICAL_PLAN §4.3, §5.3, C10).

A deal is booked with its full cash-flow schedule. Its terms can change only
while none of its flows has settled; a change regenerates the projected flows
in the same transaction. Deals are cancelled, not deleted (admins may delete
one that never settled anything).
"""

import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

from fastapi import Response
from sqlalchemy import Select, case, delete, exists, func, literal, select, update
from sqlalchemy.orm import Session

from app.core.calendar import next_business_day, weekend_message
from app.core.errors import Conflict, FieldError
from app.engines.schedule import Schedule, ScheduleInput, build_schedule
from app.models import CashFlow, Counterparty, Currency, MoneyMarketDeal, User
from app.models.enums import AuditAction, CashFlowCategory, CashFlowSource, CashFlowStatus, DealDirection, DealStatus, DealType
from app.schemas import deal as s
from app.schemas.cash_flow import CashFlowItem
from app.schemas.common import Page, csv_uuids, csv_values
from app.services import audit
from app.services.cash_flow_rows import items_for_deal, transaction_reference
from app.services.common import (
    Context,
    apply_sort,
    check_version,
    context,
    csv_response,
    decimal_places,
    get_or_404,
    paginate,
    raise_if,
    rates_at,
    rates_table,
    to_base,
    user_names,
)

NOUN = "deal"
LIVE = (DealStatus.PENDING, DealStatus.SETTLED)
TERMS = (
    "counterparty_id",
    "currency_code",
    "deal_type",
    "direction",
    "principal",
    "interest_rate",
    "day_count",
    "deal_date",
    "value_date",
    "maturity_date",
    "interest_frequency",
)
#: Serialises reference numbering: two bookings at once can't take the same number.
_REFERENCE_LOCK = 742_001


def _fmt(d: Any) -> str:
    return f"{d:%d %b %Y}"


# ---------- validation ----------


def _validate(db: Session, ctx: Context, terms: dict[str, Any]) -> None:
    errors: list[FieldError] = []
    cp = db.get(Counterparty, terms["counterparty_id"])
    if cp is None:
        errors.append(FieldError(field="counterparty_id", message="choose a counterparty"))
    elif not cp.is_active:
        errors.append(FieldError(field="counterparty_id", message=f"{cp.name} is inactive and can't be used for new deals"))

    currency = db.get(Currency, terms["currency_code"])
    if currency is None:
        errors.append(FieldError(field="currency_code", message="choose a currency"))
    elif decimal_places(terms["principal"]) > currency.minor_units:
        errors.append(FieldError(field="principal", message=f"use at most {currency.minor_units} decimal places for {currency.code}"))

    t0, deal_date, value, maturity = ctx.business_date, terms["deal_date"], terms["value_date"], terms["maturity_date"]
    if deal_date > t0:
        errors.append(FieldError(field="deal_date", message=f"can't be after the business date ({_fmt(t0)})"))
    if value <= t0:
        errors.append(FieldError(field="value_date", message=f"must be after the business date; {_fmt(t0)} is closed"))
    elif msg := weekend_message(value):
        errors.append(FieldError(field="value_date", message=msg))
    elif value < deal_date:
        errors.append(FieldError(field="value_date", message="can't be before the trade date"))
    if maturity <= value:
        errors.append(FieldError(field="maturity_date", message="must be after the value date"))
    elif msg := weekend_message(maturity):
        errors.append(FieldError(field="maturity_date", message=msg))
    elif terms["deal_type"] is DealType.OVERNIGHT and maturity != next_business_day(value):
        errors.append(FieldError(field="maturity_date", message="overnight deals mature on the next business day"))
    raise_if(errors)


def _schedule(ctx: Context, terms: dict[str, Any]) -> Schedule:
    return build_schedule(
        ScheduleInput(
            direction=terms["direction"],
            principal=terms["principal"],
            interest_rate=terms["interest_rate"],
            day_count=terms["day_count"],
            value_date=terms["value_date"],
            maturity_date=terms["maturity_date"],
            interest_frequency=terms["interest_frequency"],
            minor_units=ctx.minor_units.get(terms["currency_code"], 2),
        )
    )


def _projected_flows(ctx: Context, deal: MoneyMarketDeal, actor: User) -> list[CashFlow]:
    terms = {k: getattr(deal, k) for k in TERMS}
    return [
        CashFlow(
            transaction_reference=transaction_reference(f.date),
            deal_id=deal.id,
            counterparty_id=deal.counterparty_id,
            currency_code=deal.currency_code,
            direction=f.direction,
            category=CashFlowCategory(f.kind),
            source=CashFlowSource.DEAL_SCHEDULE,
            amount=f.amount,
            expected_date=f.date,
            status=CashFlowStatus.PROJECTED,
            created_by=actor.id,
            updated_by=actor.id,
        )
        for f in _schedule(ctx, terms).flows
    ]


# ---------- reads ----------


def _locked_expr() -> Any:
    return exists().where(CashFlow.deal_id == MoneyMarketDeal.id, CashFlow.status == CashFlowStatus.SETTLED)


def _query(ctx: Context) -> tuple[Select[Any], dict[str, Any]]:
    rates = rates_table(ctx.business_date, ctx.base_currency)
    stmt = (
        select(MoneyMarketDeal, Counterparty.name, _locked_expr().label("locked"))
        .join(Counterparty, Counterparty.id == MoneyMarketDeal.counterparty_id)
        .outerjoin(rates, rates.c.currency_code == MoneyMarketDeal.currency_code)
    )
    sorters = {
        "deal_reference": MoneyMarketDeal.deal_reference,
        "counterparty": func.lower(Counterparty.name),
        "currency_code": MoneyMarketDeal.currency_code,
        "deal_type": MoneyMarketDeal.deal_type,
        "direction": MoneyMarketDeal.direction,
        "principal": MoneyMarketDeal.principal * rates.c.rate,
        "interest_rate": MoneyMarketDeal.interest_rate,
        "value_date": MoneyMarketDeal.value_date,
        "maturity_date": MoneyMarketDeal.maturity_date,
        "settlement_status": case({st: i for i, st in enumerate(DealStatus)}, value=MoneyMarketDeal.settlement_status),
    }
    return stmt, sorters


def _filtered(stmt: Select[Any], f: s.DealFilters) -> Select[Any]:
    if f.scope == "live":
        stmt = stmt.where(MoneyMarketDeal.settlement_status.in_(LIVE))
    elif f.scope == "closed":
        stmt = stmt.where(MoneyMarketDeal.settlement_status.not_in(LIVE))
    if f.q and (q := f.q.strip()):
        stmt = stmt.where(MoneyMarketDeal.deal_reference.ilike(f"%{q}%") | Counterparty.name.ilike(f"%{q}%"))
    for column, raw in (
        (MoneyMarketDeal.currency_code, f.currency_code),
        (MoneyMarketDeal.deal_type, f.deal_type),
        (MoneyMarketDeal.direction, f.direction),
        (MoneyMarketDeal.settlement_status, f.settlement_status),
    ):
        if values := csv_values(raw):
            stmt = stmt.where(column.in_(values))
    if f.counterparty_id:
        stmt = stmt.where(MoneyMarketDeal.counterparty_id.in_(csv_uuids(f.counterparty_id)))
    ranges: list[tuple[Any, Any, Any]] = [
        (MoneyMarketDeal.maturity_date, f.maturity_from, f.maturity_to),
        (MoneyMarketDeal.value_date, f.value_from, f.value_to),
    ]
    for column, lo, hi in ranges:
        if lo:
            stmt = stmt.where(column >= lo)
        if hi:
            stmt = stmt.where(column <= hi)
    return stmt


def _item(ctx: Context, d: MoneyMarketDeal, counterparty_name: str, locked: bool) -> s.DealItem:
    fields = {k: getattr(d, k) for k in (*TERMS, "id", "deal_reference", "settlement_status", "version")}
    fields["principal"] = ctx.money(d.principal, d.currency_code)  # rounded to minor units (D4)
    return s.DealItem(counterparty_name=counterparty_name, locked=locked, **fields)


def _entity(db: Session, d: MoneyMarketDeal) -> s.Deal:
    ctx = context(db)
    counterparty_name = db.scalar(select(Counterparty.name).where(Counterparty.id == d.counterparty_id)) or "Unknown counterparty"
    statuses = list(
        db.execute(select(CashFlow.status, CashFlow.category, CashFlow.direction, CashFlow.amount).where(CashFlow.deal_id == d.id)).all()
    )
    net = sum(
        (
            a if direction.value == "IN" else -a
            for st, cat, direction, a in statuses
            if cat is CashFlowCategory.INTEREST and st not in (CashFlowStatus.CANCELLED, CashFlowStatus.FAILED)
        ),
        Decimal(0),
    )
    names = user_names(db, d.created_by, d.updated_by)
    item = _item(ctx, d, counterparty_name, any(st is CashFlowStatus.SETTLED for st, *_ in statuses))
    return s.Deal(
        **item.model_dump(),
        tenor_days=(d.maturity_date - d.value_date).days,
        net_interest=ctx.money(net, d.currency_code),
        principal_base=to_base(d.principal, d.currency_code, rates_at(db, ctx), ctx),
        flows=s.FlowCounts(
            total=len(statuses),
            settled=sum(st is CashFlowStatus.SETTLED for st, *_ in statuses),
            projected=sum(st is CashFlowStatus.PROJECTED for st, *_ in statuses),
        ),
        is_synthetic=d.is_synthetic,
        created_at=d.created_at,
        updated_at=d.updated_at,
        created_by=names.get(d.created_by) if d.created_by else None,
        updated_by=names.get(d.updated_by) if d.updated_by else None,
    )


def list_deals(db: Session, f: s.DealFilters) -> Page[s.DealItem]:
    ctx = context(db)
    stmt, sorters = _query(ctx)
    page = paginate(db, apply_sort(_filtered(stmt, f), f.sort, sorters, "maturity_date", MoneyMarketDeal.id), f.page, f.page_size)
    return Page(items=[_item(ctx, *row) for row in page.rows], total=page.total, page=page.page, page_size=page.page_size)


def get_deal(db: Session, id: uuid.UUID) -> s.Deal:
    return _entity(db, get_or_404(db, MoneyMarketDeal, id, NOUN))


def deal_cash_flows(db: Session, id: uuid.UUID) -> list[CashFlowItem]:
    get_or_404(db, MoneyMarketDeal, id, NOUN)
    return items_for_deal(db, id, context(db))


def summary(db: Session, f: s.DealFilters) -> s.DealSummary:
    ctx = context(db)
    rates = rates_table(ctx.business_date, ctx.base_currency)
    live = _filtered(
        select(MoneyMarketDeal).join(Counterparty, Counterparty.id == MoneyMarketDeal.counterparty_id),
        f.model_copy(update={"scope": "all"}),
    ).where(MoneyMarketDeal.settlement_status.in_(LIVE))
    sub = live.subquery()
    base_principal = sub.c.principal * rates.c.rate
    count, borrowed, lent, maturing = db.execute(
        select(
            func.count(),
            func.coalesce(func.sum(base_principal).filter(sub.c.direction == DealDirection.BORROW), 0),
            func.coalesce(func.sum(base_principal).filter(sub.c.direction == DealDirection.LEND), 0),
            func.count().filter(sub.c.maturity_date <= ctx.business_date + timedelta(days=30)),
        ).outerjoin(rates, rates.c.currency_code == sub.c.currency_code)
    ).one()
    nxt = db.execute(select(sub.c.id, sub.c.deal_reference, sub.c.maturity_date).order_by(sub.c.maturity_date, sub.c.id).limit(1)).first()
    return s.DealSummary(
        base_currency=ctx.base_currency,
        live=count,
        borrowed=ctx.money(borrowed, ctx.base_currency),
        lent=ctx.money(lent, ctx.base_currency),
        maturing_30d=maturing,
        next_maturity=s.NextMaturity(deal_id=nxt[0], reference=nxt[1], date=nxt[2]) if nxt else None,
    )


def preview(db: Session, body: s.DealInput) -> s.SchedulePreview:
    ctx = context(db)
    terms = body.model_dump()
    _validate(db, ctx, terms)
    sched = _schedule(ctx, terms)
    return s.SchedulePreview(
        flows=[
            s.ScheduleFlow(
                kind=f.kind,
                direction=f.direction,
                amount=f.amount,
                date=f.date,
                unadjusted_date=f.unadjusted_date,
                period=s.SchedulePeriod(start=f.period.start, end=f.period.end, days=f.period.days) if f.period else None,
            )
            for f in sched.flows
        ],
        tenor_days=sched.tenor_days,
        net_interest=sched.net_interest,
        periods=sched.periods,
        currency_code=body.currency_code,
        day_count=body.day_count,
    )


# ---------- writes ----------


def _next_reference(db: Session, ctx: Context) -> str:
    db.execute(select(func.pg_advisory_xact_lock(literal(_REFERENCE_LOCK))))
    prefix = f"MMD-{ctx.business_date.year}-"
    last = db.scalar(select(func.max(MoneyMarketDeal.deal_reference)).where(MoneyMarketDeal.deal_reference.like(f"{prefix}%")))
    number = int(last.removeprefix(prefix)) + 1 if last and last.removeprefix(prefix).isdigit() else 1
    return f"{prefix}{number:06d}"


def create(db: Session, body: s.DealInput, actor: User) -> s.Deal:
    ctx = context(db)
    terms = body.model_dump()
    _validate(db, ctx, terms)
    deal = MoneyMarketDeal(**terms, deal_reference=_next_reference(db, ctx), created_by=actor.id, updated_by=actor.id)
    db.add(deal)
    db.flush()
    db.add_all(_projected_flows(ctx, deal, actor))
    audit.record(
        db,
        actor=actor,
        action=AuditAction.CREATE,
        entity_type=NOUN,
        entity_id=deal.id,
        summary=f"Booked {deal.deal_reference} ({body.direction.value} {body.principal} {body.currency_code})",
    )
    db.commit()
    return _entity(db, deal)


def _is_locked(db: Session, deal: MoneyMarketDeal) -> bool:
    return bool(db.scalar(select(exists().where(CashFlow.deal_id == deal.id, CashFlow.status == CashFlowStatus.SETTLED))))


def amend(db: Session, id: uuid.UUID, patch: s.DealPatch, actor: User) -> s.Deal:
    deal = get_or_404(db, MoneyMarketDeal, id, NOUN)
    check_version(db, deal, patch.version, NOUN)
    if deal.settlement_status not in LIVE:
        raise Conflict(f"A {deal.settlement_status.value.lower()} deal can't be amended.", slug="locked", title="Deal is closed")
    if _is_locked(db, deal):
        raise Conflict(
            "Cash flows of this deal have settled, so its terms can't change. Cancel it and book a new deal instead.",
            slug="locked",
            title="Economics are locked",
        )
    ctx = context(db)
    current = {k: getattr(deal, k) for k in TERMS}
    requested = patch.model_dump(exclude={"version"}, exclude_none=True)
    merged = current | requested
    changes = audit.diff(current, requested)
    if not changes:
        return _entity(db, deal)
    _validate(db, ctx, merged)
    for field, (_, value) in changes.items():
        setattr(deal, field, value)
    deal.updated_by = actor.id
    # Regenerate the schedule in the same transaction (§5.3): nothing has settled, so every flow is projected.
    db.execute(delete(CashFlow).where(CashFlow.deal_id == deal.id, CashFlow.status == CashFlowStatus.PROJECTED))
    db.flush()
    db.add_all(_projected_flows(ctx, deal, actor))
    audit.record(
        db,
        actor=actor,
        action=AuditAction.UPDATE,
        entity_type=NOUN,
        entity_id=deal.id,
        summary=f"Amended {deal.deal_reference}; schedule regenerated",
        changes=changes,
    )
    db.commit()
    db.refresh(deal)
    return _entity(db, deal)


def cancel_projected_flows(db: Session, deal_id: uuid.UUID, actor: User) -> int:
    result = db.execute(
        update(CashFlow)
        .where(CashFlow.deal_id == deal_id, CashFlow.status == CashFlowStatus.PROJECTED)
        .values(status=CashFlowStatus.CANCELLED, version=CashFlow.version + 1, updated_by=actor.id, updated_at=func.now()),
        execution_options={"synchronize_session": False},
    )
    return int(getattr(result, "rowcount", 0) or 0)


def cancel(db: Session, id: uuid.UUID, version: int, actor: User) -> s.Deal:
    deal = get_or_404(db, MoneyMarketDeal, id, NOUN)
    check_version(db, deal, version, NOUN)
    if deal.settlement_status not in LIVE:
        raise Conflict(f"A {deal.settlement_status.value.lower()} deal can't be cancelled.", slug="locked", title="Can't cancel")
    n = cancel_projected_flows(db, deal.id, actor)
    deal.settlement_status = DealStatus.CANCELLED
    deal.updated_by = actor.id
    audit.record(
        db,
        actor=actor,
        action=AuditAction.CANCEL,
        entity_type=NOUN,
        entity_id=deal.id,
        summary=f"Cancelled {deal.deal_reference}; {n} projected flows cancelled",
    )
    db.commit()
    db.expire_all()
    return _entity(db, get_or_404(db, MoneyMarketDeal, id, NOUN))


def delete_deal(db: Session, id: uuid.UUID, version: int, actor: User) -> None:
    deal = get_or_404(db, MoneyMarketDeal, id, NOUN)
    check_version(db, deal, version, NOUN)
    if _is_locked(db, deal):
        raise Conflict(
            "Cash flows of this deal have settled. Cancel it instead, so the history stays intact.",
            slug="in-use",
            title="Has settled flows",
        )
    reference = deal.deal_reference
    db.execute(delete(CashFlow).where(CashFlow.deal_id == deal.id))
    db.delete(deal)
    audit.record(db, actor=actor, action=AuditAction.DELETE, entity_type=NOUN, entity_id=id, summary=f"Deleted {reference}")
    db.commit()


def export_csv(db: Session, f: s.DealFilters, actor: User) -> Response:
    ctx = context(db)
    stmt, sorters = _query(ctx)
    rows = db.execute(apply_sort(_filtered(stmt, f), f.sort, sorters, "maturity_date", MoneyMarketDeal.id)).all()
    header = ["id", "deal_reference", "counterparty", *TERMS[1:], "settlement_status"]
    response, count = csv_response(
        f"deals_{ctx.business_date}.csv",
        header,
        (
            [d.id, d.deal_reference, name, *(getattr(getattr(d, k), "value", getattr(d, k)) for k in TERMS[1:]), d.settlement_status.value]
            for d, name, _ in rows
        ),
    )
    audit.record(db, actor=actor, action=AuditAction.EXPORT, entity_type=NOUN, entity_id=None, summary=f"Exported {count} deals (CSV)")
    db.commit()
    return response
