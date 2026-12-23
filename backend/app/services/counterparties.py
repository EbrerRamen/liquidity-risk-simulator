"""Counterparties: list, read, summary, rating history, create, update, delete, export (TECHNICAL_PLAN §4.3, A5, A14)."""

import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

from fastapi import Response
from sqlalchemy import Select, String, and_, case, cast, false, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.errors import Conflict, FieldError
from app.models import (
    CashFlow,
    Counterparty,
    CounterpartyRatingHistory,
    Country,
    CurrencyExposure,
    FundingSource,
    LiquidAsset,
    MoneyMarketDeal,
    User,
)
from app.models.enums import AuditAction, CashFlowStatus, CreditRating, DealDirection, DealStatus, RiskBand
from app.schemas import counterparty as s
from app.schemas.common import Page, csv_values
from app.services import audit
from app.services.common import (
    Context,
    apply_sort,
    check_version,
    context,
    csv_response,
    get_or_404,
    paginate,
    raise_if,
    rates_table,
    user_names,
)

NOUN = "counterparty"
LIVE_DEALS = (DealStatus.PENDING, DealStatus.SETTLED)
PAYMENT_WINDOW_DAYS = 180
_RATING_RANK = {r: i for i, r in enumerate(CreditRating)}
_BAND_RANK = {b: i for i, b in enumerate(RiskBand)}


# ---------- exposure, in the base currency at S_c(T0) ----------


def _exposure_columns(ctx: Context) -> tuple[Any, Any, Any, list[Any]]:
    """(funding, credit, open_deals) expressions per counterparty, and the outer joins they need."""
    rates = rates_table(ctx.business_date, ctx.base_currency)
    deals = (
        select(
            MoneyMarketDeal.counterparty_id.label("cp"),
            func.sum(case((MoneyMarketDeal.direction == DealDirection.BORROW, MoneyMarketDeal.principal * rates.c.rate), else_=0)).label(
                "funding"
            ),
            func.sum(case((MoneyMarketDeal.direction == DealDirection.LEND, MoneyMarketDeal.principal * rates.c.rate), else_=0)).label(
                "credit"
            ),
            func.count().label("open_deals"),
        )
        .outerjoin(rates, rates.c.currency_code == MoneyMarketDeal.currency_code)
        .where(MoneyMarketDeal.settlement_status.in_(LIVE_DEALS))
        .group_by(MoneyMarketDeal.counterparty_id)
        .subquery("deal_exposure")
    )
    rates2 = rates_table(ctx.business_date, ctx.base_currency)
    funding = (
        select(FundingSource.counterparty_id.label("cp"), func.sum(FundingSource.utilized_amount * rates2.c.rate).label("amount"))
        .outerjoin(rates2, rates2.c.currency_code == FundingSource.currency_code)
        .where(FundingSource.counterparty_id.is_not(None))
        .group_by(FundingSource.counterparty_id)
        .subquery("funding_exposure")
    )
    rates3 = rates_table(ctx.business_date, ctx.base_currency)
    issued = (
        select(LiquidAsset.issuer_counterparty_id.label("cp"), func.sum(LiquidAsset.market_value * rates3.c.rate).label("amount"))
        .outerjoin(rates3, rates3.c.currency_code == LiquidAsset.currency_code)
        .where(LiquidAsset.issuer_counterparty_id.is_not(None))
        .group_by(LiquidAsset.issuer_counterparty_id)
        .subquery("issued_exposure")
    )
    funding_total = func.coalesce(deals.c.funding, 0) + func.coalesce(funding.c.amount, 0)
    credit_total = func.coalesce(deals.c.credit, 0) + func.coalesce(issued.c.amount, 0)
    open_deals = func.coalesce(deals.c.open_deals, 0)
    joins = [(deals, deals.c.cp == Counterparty.id), (funding, funding.c.cp == Counterparty.id), (issued, issued.c.cp == Counterparty.id)]
    return funding_total, credit_total, open_deals, joins


def _base_query(ctx: Context) -> tuple[Select[Any], dict[str, Any]]:
    funding, credit, open_deals, joins = _exposure_columns(ctx)
    stmt = select(Counterparty, funding.label("funding"), credit.label("credit"), open_deals.label("open_deals"))
    for target, on in joins:
        stmt = stmt.outerjoin(target, on)
    sorters = {
        "name": func.lower(Counterparty.name),
        "counterparty_type": Counterparty.counterparty_type,
        "country_code": Counterparty.country_code,
        "credit_rating": case(_RATING_RANK, value=Counterparty.credit_rating),
        "risk_classification": case(_BAND_RANK, value=Counterparty.risk_classification),
        "model_band": Counterparty.id,  # no model assessments until Phase 6: keeps the id order
        "funding": funding,
        "credit": credit,
        "open_deals": open_deals,
        "updated_at": Counterparty.updated_at,
    }
    return stmt, sorters


def _filtered(stmt: Select[Any], f: s.CounterpartyFilters) -> Select[Any]:
    if f.q and (q := f.q.strip()):
        stmt = stmt.where(Counterparty.name.ilike(f"%{q}%") | (cast(Counterparty.id, String) == q.lower()))
    if f.id:
        stmt = stmt.where(Counterparty.id == f.id)
    if types := csv_values(f.counterparty_type):
        stmt = stmt.where(Counterparty.counterparty_type.in_(types))
    if countries := csv_values(f.country_code):
        stmt = stmt.where(Counterparty.country_code.in_(countries))
    if bands := csv_values(f.risk_classification):
        stmt = stmt.where(Counterparty.risk_classification.in_(bands))
    # Model bands and disagreements need risk assessments (Phase 6): until then nothing matches.
    if csv_values(f.model_band) or f.disagreement:
        stmt = stmt.where(false())
    if f.status != "all":
        stmt = stmt.where(Counterparty.is_active.is_(f.status == "active"))
    return stmt


def _exposure(ctx: Context, funding: Decimal | None, credit: Decimal | None) -> s.CounterpartyExposure:
    return s.CounterpartyExposure(
        funding=ctx.money(funding or Decimal(0), ctx.base_currency),
        credit=ctx.money(credit or Decimal(0), ctx.base_currency),
        currency=ctx.base_currency,
    )


def _item(ctx: Context, cp: Counterparty, funding: Decimal, credit: Decimal, open_deals: int) -> s.CounterpartyItem:
    return s.CounterpartyItem(
        id=cp.id,
        name=cp.name,
        counterparty_type=cp.counterparty_type,
        country_code=cp.country_code,
        credit_rating=cp.credit_rating,
        risk_classification=cp.risk_classification,
        is_active=cp.is_active,
        latest_assessment=None,
        exposure=_exposure(ctx, funding, credit),
        open_deals=open_deals,
        updated_at=cp.updated_at,
        version=cp.version,
    )


def _entity(db: Session, cp: Counterparty) -> s.Counterparty:
    names = user_names(db, cp.created_by, cp.updated_by)
    return s.Counterparty(
        id=cp.id,
        name=cp.name,
        counterparty_type=cp.counterparty_type,
        country_code=cp.country_code,
        credit_rating=cp.credit_rating,
        risk_classification=cp.risk_classification,
        is_active=cp.is_active,
        is_synthetic=cp.is_synthetic,
        version=cp.version,
        created_at=cp.created_at,
        updated_at=cp.updated_at,
        created_by=names.get(cp.created_by) if cp.created_by else None,
        updated_by=names.get(cp.updated_by) if cp.updated_by else None,
    )


# ---------- reads ----------


def list_counterparties(db: Session, f: s.CounterpartyFilters) -> Page[s.CounterpartyItem]:
    ctx = context(db)
    stmt, sorters = _base_query(ctx)
    stmt = apply_sort(_filtered(stmt, f), f.sort, sorters, "name", Counterparty.id)
    page = paginate(db, stmt, f.page, f.page_size)
    return Page(items=[_item(ctx, *row) for row in page.rows], total=page.total, page=page.page, page_size=page.page_size)


def get_counterparty(db: Session, id: uuid.UUID) -> s.Counterparty:
    return _entity(db, get_or_404(db, Counterparty, id, NOUN))


def summary(db: Session, id: uuid.UUID) -> s.CounterpartySummary:
    ctx = context(db)
    get_or_404(db, Counterparty, id, NOUN)
    stmt, _ = _base_query(ctx)
    row = db.execute(stmt.where(Counterparty.id == id)).one()
    funding, credit, open_deals = row[1], row[2], row[3]

    t0 = ctx.business_date
    window = and_(
        CashFlow.counterparty_id == id, CashFlow.expected_date > t0 - timedelta(days=PAYMENT_WINDOW_DAYS), CashFlow.expected_date <= t0
    )
    settled = and_(window, CashFlow.status == CashFlowStatus.SETTLED)
    delay = func.greatest(CashFlow.actual_date - CashFlow.expected_date, 0)
    n_settled, on_time, avg_delay = db.execute(
        select(func.count(), func.count().filter(CashFlow.actual_date <= CashFlow.expected_date), func.avg(delay)).where(settled)
    ).one()
    failed = db.scalar(select(func.count()).where(window, CashFlow.status == CashFlowStatus.FAILED)) or 0
    total_flows = db.scalar(select(func.count()).where(CashFlow.counterparty_id == id)) or 0

    return s.CounterpartySummary(
        counterparty_id=id,
        as_of=t0,
        exposure=_exposure(ctx, funding, credit),
        open_deals=open_deals,
        cash_flows=total_flows,
        payment_behaviour=s.PaymentBehaviour(
            window_days=PAYMENT_WINDOW_DAYS,
            settled=n_settled,
            on_time_rate=(Decimal(on_time) / n_settled).quantize(Decimal("0.0001")) if n_settled else Decimal("0.0000"),
            avg_delay_days=Decimal(avg_delay or 0).quantize(Decimal("0.1")),
            failed=failed,
        ),
        latest_assessment=None,
    )


def rating_history(db: Session, id: uuid.UUID) -> list[s.RatingHistoryItem]:
    get_or_404(db, Counterparty, id, NOUN)
    rows = db.execute(
        select(CounterpartyRatingHistory.credit_rating, CounterpartyRatingHistory.effective_date)
        .where(CounterpartyRatingHistory.counterparty_id == id)
        .order_by(CounterpartyRatingHistory.effective_date.desc())
    ).all()
    return [s.RatingHistoryItem(credit_rating=r, effective_date=d) for r, d in rows]


# ---------- writes ----------


def _check(db: Session, name: str | None, country: str | None, except_id: uuid.UUID | None) -> None:
    if country is not None and db.get(Country, country) is None:
        raise_if([FieldError(field="country_code", message="unknown country")])
    if name is not None:
        same_name = select(Counterparty.name).where(func.lower(Counterparty.name) == name.lower())
        if except_id is not None:
            same_name = same_name.where(Counterparty.id != except_id)
        if taken := db.scalar(same_name):
            raise Conflict(
                f'"{taken}" already exists.',
                slug="duplicate",
                title="Name already used",
                errors=[FieldError(field="name", message="A counterparty with this name already exists")],
            )


def _record_rating(db: Session, ctx: Context, cp: Counterparty) -> None:
    """One rating per counterparty per business date: a same-day change replaces it (A14)."""
    stmt = insert(CounterpartyRatingHistory).values(counterparty_id=cp.id, credit_rating=cp.credit_rating, effective_date=ctx.business_date)
    db.execute(
        stmt.on_conflict_do_update(
            index_elements=["counterparty_id", "effective_date"], set_={"credit_rating": stmt.excluded.credit_rating}
        )
    )


def create(db: Session, body: s.CounterpartyInput, actor: User) -> s.Counterparty:
    _check(db, body.name, body.country_code, None)
    cp = Counterparty(**body.model_dump(), created_by=actor.id, updated_by=actor.id)
    db.add(cp)
    db.flush()
    _record_rating(db, context(db), cp)
    audit.record(db, actor=actor, action=AuditAction.CREATE, entity_type=NOUN, entity_id=cp.id, summary=f"Created {cp.name}")
    db.commit()
    return _entity(db, cp)


def update(db: Session, id: uuid.UUID, patch: s.CounterpartyPatch, actor: User) -> s.Counterparty:
    cp = get_or_404(db, Counterparty, id, NOUN)
    check_version(db, cp, patch.version, NOUN)
    requested = patch.model_dump(exclude={"version"}, exclude_none=True)
    _check(db, requested.get("name"), requested.get("country_code"), cp.id)
    changes = audit.diff({k: getattr(cp, k) for k in requested}, requested)
    if changes:
        for field, (_, value) in changes.items():
            setattr(cp, field, value)
        cp.updated_by = actor.id
        db.flush()
        if "credit_rating" in changes:
            _record_rating(db, context(db), cp)
        audit.record(
            db, actor=actor, action=AuditAction.UPDATE, entity_type=NOUN, entity_id=cp.id, summary=f"Updated {cp.name}", changes=changes
        )
        db.commit()
        db.refresh(cp)
    return _entity(db, cp)


def delete(db: Session, id: uuid.UUID, version: int, actor: User) -> None:
    cp = get_or_404(db, Counterparty, id, NOUN)
    check_version(db, cp, version, NOUN)
    references = [
        ("deal", db.scalar(select(func.count()).where(MoneyMarketDeal.counterparty_id == id))),
        ("cash flow", db.scalar(select(func.count()).where(CashFlow.counterparty_id == id))),
        ("funding source", db.scalar(select(func.count()).where(FundingSource.counterparty_id == id))),
        ("security", db.scalar(select(func.count()).where(LiquidAsset.issuer_counterparty_id == id))),
        ("currency exposure", db.scalar(select(func.count()).where(CurrencyExposure.counterparty_id == id))),
    ]
    used = [f"{n} {noun}{'s' if n != 1 else ''}" for noun, n in references if n]
    if used:
        raise Conflict(
            f"{cp.name} is referenced by {' and '.join(used)}. Deactivate it instead, so history stays intact.",
            slug="in-use",
            title="Still referenced",
        )
    db.query(CounterpartyRatingHistory).filter(CounterpartyRatingHistory.counterparty_id == id).delete()
    name = cp.name
    db.delete(cp)
    audit.record(db, actor=actor, action=AuditAction.DELETE, entity_type=NOUN, entity_id=id, summary=f"Deleted {name}")
    db.commit()


def export_csv(db: Session, f: s.CounterpartyFilters, actor: User) -> Response:
    ctx = context(db)
    stmt, sorters = _base_query(ctx)
    rows = db.execute(apply_sort(_filtered(stmt, f), f.sort, sorters, "name", Counterparty.id)).all()
    header = [
        "id",
        "name",
        "counterparty_type",
        "country_code",
        "credit_rating",
        "risk_classification",
        "funding_base",
        "credit_base",
        "base_currency",
        "open_deals",
        "is_active",
        "updated_at",
    ]
    response, count = csv_response(
        f"counterparties_{ctx.business_date}.csv",
        header,
        (
            [
                cp.id,
                cp.name,
                cp.counterparty_type.value,
                cp.country_code,
                cp.credit_rating.value,
                cp.risk_classification.value,
                ctx.money(fu, ctx.base_currency),
                ctx.money(cr, ctx.base_currency),
                ctx.base_currency,
                n,
                cp.is_active,
                cp.updated_at.isoformat(),
            ]
            for cp, fu, cr, n in rows
        ),
    )
    audit.record(
        db, actor=actor, action=AuditAction.EXPORT, entity_type=NOUN, entity_id=None, summary=f"Exported {count} counterparties (CSV)"
    )
    db.commit()
    return response
