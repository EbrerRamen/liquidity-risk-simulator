"""Cash flows (TECHNICAL_PLAN §4.3, §5.4, A10).

Views are relative to the business date: upcoming, overdue (projected but
past due), settled, all. Manual flows can be added, edited and cancelled while
projected; scheduled flows change only through their deal. Settling or failing
a deal's principal moves the deal's status.
"""

import uuid
from datetime import date
from typing import Any

from fastapi import Response
from sqlalchemy import Select, case, func, select
from sqlalchemy.orm import Session

from app.core.errors import Conflict, FieldError
from app.core.rbac import has_role
from app.models import CashAccount, CashFlow, Counterparty, Currency, MoneyMarketDeal, User
from app.models.enums import AuditAction, CashFlowCategory, CashFlowSource, CashFlowStatus, DealStatus, FlowDirection, Role
from app.schemas import cash_flow as s
from app.schemas.common import Page, csv_uuids, csv_values
from app.services import audit
from app.services.cash_flow_rows import item_query, to_item, transaction_reference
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
from app.services.deals import cancel_projected_flows

NOUN = "cash flow"
DEFAULT_SORT = {"upcoming": "expected_date", "overdue": "expected_date", "settled": "-actual_date", "all": "-expected_date"}


def _fmt(d: date) -> str:
    return f"{d:%d %b %Y}"


# ---------- reads ----------


def _in_view(stmt: Select[Any], view: s.View, t0: date) -> Select[Any]:
    projected = CashFlow.status == CashFlowStatus.PROJECTED
    if view == "upcoming":
        return stmt.where(projected, CashFlow.expected_date > t0)
    if view == "overdue":
        return stmt.where(projected, CashFlow.expected_date <= t0)
    if view == "settled":
        return stmt.where(CashFlow.status == CashFlowStatus.SETTLED)
    return stmt


def _query(ctx: Context) -> tuple[Select[Any], dict[str, Any]]:
    rates = rates_table(ctx.business_date, ctx.base_currency)
    stmt = item_query().outerjoin(rates, rates.c.currency_code == CashFlow.currency_code)
    sorters = {
        "expected_date": CashFlow.expected_date,
        "actual_date": CashFlow.actual_date,
        "transaction_reference": CashFlow.transaction_reference,
        "currency_code": CashFlow.currency_code,
        "direction": CashFlow.direction,
        "category": case({c: i for i, c in enumerate(CashFlowCategory)}, value=CashFlow.category),
        "amount": CashFlow.amount * rates.c.rate,
        "status": CashFlow.status,
    }
    return stmt, sorters


def _filtered(stmt: Select[Any], f: s.CashFlowFilters, t0: date) -> Select[Any]:
    stmt = _in_view(stmt, f.view, t0)
    if f.q and (q := f.q.strip()):
        like = f"%{q}%"
        stmt = stmt.where(
            CashFlow.transaction_reference.ilike(like) | MoneyMarketDeal.deal_reference.ilike(like) | Counterparty.name.ilike(like)
        )
    for column, raw in (
        (CashFlow.direction, f.direction),
        (CashFlow.status, f.status),
        (CashFlow.category, f.category),
        (CashFlow.source, f.source),
        (CashFlow.currency_code, f.currency_code),
    ):
        if values := csv_values(raw):
            stmt = stmt.where(column.in_(values))
    if f.counterparty_id:
        stmt = stmt.where(CashFlow.counterparty_id.in_(csv_uuids(f.counterparty_id)))
    if f.deal_id:
        stmt = stmt.where(CashFlow.deal_id == f.deal_id)
    if f.expected_from:
        stmt = stmt.where(CashFlow.expected_date >= f.expected_from)
    if f.expected_to:
        stmt = stmt.where(CashFlow.expected_date <= f.expected_to)
    return stmt


def _actions(flow: CashFlow, user: User) -> s.Actions:
    analyst = has_role(user.role, Role.RISK_ANALYST)
    projected = flow.status is CashFlowStatus.PROJECTED
    manual = flow.source is CashFlowSource.MANUAL
    return s.Actions(
        settle=analyst and projected,
        fail=analyst and projected,
        edit=analyst and manual and projected,
        cancel=analyst and manual and projected,
        delete=has_role(user.role, Role.ADMIN) and manual and flow.status is not CashFlowStatus.SETTLED,
    )


def _entity(db: Session, flow: CashFlow, user: User) -> s.CashFlow:
    ctx = context(db)
    deal_reference = db.scalar(select(MoneyMarketDeal.deal_reference).where(MoneyMarketDeal.id == flow.deal_id)) if flow.deal_id else None
    cp_name = db.scalar(select(Counterparty.name).where(Counterparty.id == flow.counterparty_id)) if flow.counterparty_id else None
    names = user_names(db, flow.created_by, flow.updated_by)
    return s.CashFlow(
        **to_item(flow, deal_reference, cp_name, ctx).model_dump(),
        note=flow.note,
        amount_base=to_base(flow.amount, flow.currency_code, rates_at(db, ctx), ctx),
        is_synthetic=flow.is_synthetic,
        actions=_actions(flow, user),
        created_at=flow.created_at,
        updated_at=flow.updated_at,
        created_by=names.get(flow.created_by) if flow.created_by else None,
        updated_by=names.get(flow.updated_by) if flow.updated_by else None,
    )


def list_cash_flows(db: Session, f: s.CashFlowFilters) -> Page[s.CashFlowItem]:
    ctx = context(db)
    stmt, sorters = _query(ctx)
    stmt = apply_sort(_filtered(stmt, f, ctx.business_date), f.sort, sorters, DEFAULT_SORT[f.view], CashFlow.id)
    page = paginate(db, stmt, f.page, f.page_size)
    return Page(
        items=[to_item(cf, ref, name, ctx) for cf, ref, name in page.rows],
        total=page.total,
        page=page.page,
        page_size=page.page_size,
    )


def get_cash_flow(db: Session, id: uuid.UUID, user: User) -> s.CashFlow:
    return _entity(db, get_or_404(db, CashFlow, id, NOUN), user)


def summary(db: Session, f: s.CashFlowFilters) -> s.CashFlowSummary:
    """Counts and base-currency totals per view, scoped by currency only (for the view badges)."""
    ctx = context(db)
    t0 = ctx.business_date
    since = db.scalar(select(func.min(CashAccount.opening_date))) or t0
    rates = rates_table(t0, ctx.base_currency)
    currencies = csv_values(f.currency_code)

    def totals(where: Any, amount: Any) -> s.Totals:
        base = amount * rates.c.rate
        stmt = (
            select(
                func.count(),
                func.coalesce(func.sum(base).filter(CashFlow.direction == FlowDirection.IN), 0),
                func.coalesce(func.sum(base).filter(CashFlow.direction == FlowDirection.OUT), 0),
            )
            .select_from(CashFlow)
            .outerjoin(rates, rates.c.currency_code == CashFlow.currency_code)
            .where(where)
        )
        if currencies:
            stmt = stmt.where(CashFlow.currency_code.in_(currencies))
        count, inflows, outflows = db.execute(stmt).one()
        return s.Totals(count=count, inflows=ctx.money(inflows, ctx.base_currency), outflows=ctx.money(outflows, ctx.base_currency))

    projected = CashFlow.status == CashFlowStatus.PROJECTED
    return s.CashFlowSummary(
        base_currency=ctx.base_currency,
        as_of=t0,
        settled_since=since,
        upcoming=totals(projected & (CashFlow.expected_date > t0), CashFlow.amount),
        overdue=totals(projected & (CashFlow.expected_date <= t0), CashFlow.amount),
        settled=totals((CashFlow.status == CashFlowStatus.SETTLED) & (CashFlow.actual_date > since), CashFlow.settled_amount),
    )


# ---------- writes ----------


def _validate_manual(db: Session, ctx: Context, terms: dict[str, Any]) -> None:
    errors: list[FieldError] = []
    if terms["category"] not in s.MANUAL_CATEGORIES:
        errors.append(FieldError(field="category", message="principal and interest come from deal schedules; choose another category"))
    currency = db.get(Currency, terms["currency_code"])
    if currency is None:
        errors.append(FieldError(field="currency_code", message="choose a currency"))
    elif decimal_places(terms["amount"]) > currency.minor_units:
        errors.append(FieldError(field="amount", message=f"use at most {currency.minor_units} decimal places for {currency.code}"))
    if terms["expected_date"] <= ctx.business_date:
        errors.append(
            FieldError(
                field="expected_date",
                message=f"must be after the business date ({_fmt(ctx.business_date)}); record past flows by settling them",
            )
        )
    if terms.get("counterparty_id") and db.get(Counterparty, terms["counterparty_id"]) is None:
        errors.append(FieldError(field="counterparty_id", message="unknown counterparty"))
    raise_if(errors)


def create(db: Session, body: s.CashFlowInput, actor: User) -> s.CashFlow:
    ctx = context(db)
    terms = body.model_dump()
    _validate_manual(db, ctx, terms)
    flow = CashFlow(
        **terms,
        transaction_reference=transaction_reference(body.expected_date, manual=True),
        source=CashFlowSource.MANUAL,
        status=CashFlowStatus.PROJECTED,
        created_by=actor.id,
        updated_by=actor.id,
    )
    db.add(flow)
    db.flush()
    audit.record(
        db, actor=actor, action=AuditAction.CREATE, entity_type=NOUN, entity_id=flow.id, summary=f"Created {flow.transaction_reference}"
    )
    db.commit()
    return _entity(db, flow, actor)


def update(db: Session, id: uuid.UUID, patch: s.CashFlowPatch, actor: User) -> s.CashFlow:
    flow = get_or_404(db, CashFlow, id, NOUN)
    check_version(db, flow, patch.version, NOUN)
    if flow.source is not CashFlowSource.MANUAL:
        raise Conflict("This flow comes from a deal schedule. Amend the deal to change it.", slug="locked", title="Scheduled flow")
    if flow.status is not CashFlowStatus.PROJECTED:
        raise Conflict(f"A {flow.status.value.lower()} cash flow can't be edited.", slug="locked", title="Not editable")
    fields = ("direction", "category", "currency_code", "amount", "expected_date", "counterparty_id")
    current = {k: getattr(flow, k) for k in fields}
    requested = patch.model_dump(exclude={"version"}, exclude_unset=True)
    changes = audit.diff(current, requested)
    if changes:
        _validate_manual(db, context(db), current | requested)
        for field, (_, value) in changes.items():
            setattr(flow, field, value)
        flow.updated_by = actor.id
        audit.record(
            db,
            actor=actor,
            action=AuditAction.UPDATE,
            entity_type=NOUN,
            entity_id=flow.id,
            summary=f"Updated {flow.transaction_reference}",
            changes=changes,
        )
        db.commit()
        db.refresh(flow)
    return _entity(db, flow, actor)


def _open(db: Session, id: uuid.UUID, version: int) -> CashFlow:
    flow = get_or_404(db, CashFlow, id, NOUN)
    check_version(db, flow, version, NOUN)
    if flow.status is not CashFlowStatus.PROJECTED:
        raise Conflict(f"This cash flow is already {flow.status.value.lower()}.", slug="locked", title="Already closed")
    return flow


def _sync_deal(db: Session, flow: CashFlow, actor: User) -> None:
    """Keep the deal's status in step with its principal flows."""
    if flow.deal_id is None or flow.category is not CashFlowCategory.PRINCIPAL:
        return
    deal = db.get(MoneyMarketDeal, flow.deal_id)
    if deal is None:
        return
    if flow.status is CashFlowStatus.SETTLED and flow.expected_date == deal.value_date and deal.settlement_status is DealStatus.PENDING:
        deal.settlement_status = DealStatus.SETTLED
    elif flow.status is CashFlowStatus.SETTLED and flow.expected_date == deal.maturity_date:
        deal.settlement_status = DealStatus.MATURED
    elif flow.status is CashFlowStatus.FAILED and flow.expected_date == deal.value_date:
        deal.settlement_status = DealStatus.FAILED
        db.flush()
        cancel_projected_flows(db, deal.id, actor)
    else:
        return
    deal.updated_by = actor.id


def settle(db: Session, id: uuid.UUID, body: s.SettleInput, actor: User) -> s.CashFlow:
    flow = _open(db, id, body.version)
    ctx = context(db)
    errors: list[FieldError] = []
    account_opening = db.scalar(select(CashAccount.opening_date).where(CashAccount.currency_code == flow.currency_code))
    if body.actual_date > ctx.business_date:
        errors.append(FieldError(field="actual_date", message=f"can't be after the business date ({_fmt(ctx.business_date)})"))
    elif account_opening and body.actual_date <= account_opening:
        errors.append(
            FieldError(
                field="actual_date", message=f"must be after the {flow.currency_code} cash account's opening date ({_fmt(account_opening)})"
            )
        )
    minor = ctx.minor_units.get(flow.currency_code, 2)
    if decimal_places(body.settled_amount) > minor:
        errors.append(FieldError(field="settled_amount", message=f"use at most {minor} decimal places for {flow.currency_code}"))
    note = (body.note or "").strip() or None
    if body.settled_amount != flow.amount and not note:
        errors.append(FieldError(field="note", message="explain why the amount differs from the expected amount"))
    raise_if(errors)

    flow.status = CashFlowStatus.SETTLED
    flow.actual_date = body.actual_date
    flow.settled_amount = body.settled_amount
    flow.note = note
    flow.updated_by = actor.id
    _sync_deal(db, flow, actor)
    amount = ctx.money(body.settled_amount, flow.currency_code)
    summary = f"Settled {flow.transaction_reference}: {amount} {flow.currency_code} on {body.actual_date}"
    audit.record(db, actor=actor, action=AuditAction.SETTLE, entity_type=NOUN, entity_id=flow.id, summary=summary)
    db.commit()
    db.refresh(flow)
    return _entity(db, flow, actor)


def fail(db: Session, id: uuid.UUID, body: s.FailInput, actor: User) -> s.CashFlow:
    flow = _open(db, id, body.version)
    note = body.note.strip()
    if len(note) < 5:
        raise_if([FieldError(field="note", message="give the reason (at least 5 characters)")])
    flow.status = CashFlowStatus.FAILED
    flow.note = note
    flow.updated_by = actor.id
    _sync_deal(db, flow, actor)
    audit.record(
        db,
        actor=actor,
        action=AuditAction.FAIL,
        entity_type=NOUN,
        entity_id=flow.id,
        summary=f"Failed {flow.transaction_reference}: {note}",
    )
    db.commit()
    db.refresh(flow)
    return _entity(db, flow, actor)


def cancel(db: Session, id: uuid.UUID, version: int, actor: User) -> s.CashFlow:
    flow = _open(db, id, version)
    if flow.source is not CashFlowSource.MANUAL:
        raise Conflict("Cancel the deal to cancel its scheduled flows.", slug="locked", title="Scheduled flow")
    flow.status = CashFlowStatus.CANCELLED
    flow.updated_by = actor.id
    audit.record(
        db, actor=actor, action=AuditAction.CANCEL, entity_type=NOUN, entity_id=flow.id, summary=f"Cancelled {flow.transaction_reference}"
    )
    db.commit()
    db.refresh(flow)
    return _entity(db, flow, actor)


def delete(db: Session, id: uuid.UUID, version: int, actor: User) -> None:
    flow = get_or_404(db, CashFlow, id, NOUN)
    check_version(db, flow, version, NOUN)
    if flow.source is not CashFlowSource.MANUAL:
        raise Conflict(
            "Only manual cash flows can be deleted. Scheduled flows belong to their deal.", slug="in-use", title="Scheduled flow"
        )
    if flow.status is CashFlowStatus.SETTLED:
        raise Conflict("Settled cash flows are part of the cash history and can't be deleted.", slug="in-use", title="Settled")
    reference = flow.transaction_reference
    db.delete(flow)
    audit.record(db, actor=actor, action=AuditAction.DELETE, entity_type=NOUN, entity_id=id, summary=f"Deleted {reference}")
    db.commit()


def export_csv(db: Session, f: s.CashFlowFilters, actor: User) -> Response:
    ctx = context(db)
    stmt, sorters = _query(ctx)
    rows = db.execute(apply_sort(_filtered(stmt, f, ctx.business_date), f.sort, sorters, DEFAULT_SORT[f.view], CashFlow.id)).all()
    header = [
        "id",
        "transaction_reference",
        "deal_reference",
        "counterparty",
        "currency_code",
        "direction",
        "category",
        "source",
        "amount",
        "expected_date",
        "status",
        "settled_amount",
        "actual_date",
    ]
    response, count = csv_response(
        f"cash_flows_{ctx.business_date}.csv",
        header,
        (
            [
                cf.id,
                cf.transaction_reference,
                ref,
                name,
                cf.currency_code,
                cf.direction.value,
                cf.category.value,
                cf.source.value,
                cf.amount,
                cf.expected_date,
                cf.status.value,
                cf.settled_amount,
                cf.actual_date,
            ]
            for cf, ref, name in rows
        ),
    )
    audit.record(db, actor=actor, action=AuditAction.EXPORT, entity_type=NOUN, entity_id=None, summary=f"Exported {count} cash flows (CSV)")
    db.commit()
    return response
