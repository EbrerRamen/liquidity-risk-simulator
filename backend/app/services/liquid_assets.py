"""The securities buffer (TECHNICAL_PLAN §4.3, A1, §5.5): liquidity value = MV x (1 - haircut), zero when encumbered."""

import uuid
from decimal import Decimal
from typing import Any

from fastapi import Response
from sqlalchemy import Select, case, func, select
from sqlalchemy.orm import Session

from app.core.errors import FieldError
from app.models import Counterparty, Currency, LiquidAsset, User
from app.models.enums import AssetClass, AuditAction
from app.schemas import positions as s
from app.schemas.common import Page, csv_values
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

NOUN = "liquid asset"
FIELDS = ("name", "asset_class", "currency_code", "issuer_counterparty_id", "market_value", "haircut", "is_encumbered", "maturity_date")
#: SQL for the liquidity value in the asset's currency.
LIQUIDITY_VALUE = case((LiquidAsset.is_encumbered, 0), else_=LiquidAsset.market_value * (1 - LiquidAsset.haircut))


def _query(ctx: Context) -> tuple[Any, dict[str, Any]]:  # (Select of row and joined names, sorters)
    rates = rates_table(ctx.business_date, ctx.base_currency)
    stmt = (
        select(LiquidAsset, Counterparty.name)
        .outerjoin(Counterparty, Counterparty.id == LiquidAsset.issuer_counterparty_id)
        .outerjoin(rates, rates.c.currency_code == LiquidAsset.currency_code)
    )
    sorters: dict[str, Any] = {
        "security_id": LiquidAsset.security_id,
        "name": func.lower(LiquidAsset.name),
        "asset_class": case({c: i for i, c in enumerate(AssetClass)}, value=LiquidAsset.asset_class),
        "currency_code": LiquidAsset.currency_code,
        "market_value": LiquidAsset.market_value * rates.c.rate,
        "haircut": LiquidAsset.haircut,
        "liquidity_value": LIQUIDITY_VALUE * rates.c.rate,
        "maturity_date": LiquidAsset.maturity_date,
    }
    return stmt, sorters


def _filtered(stmt: Select[Any], f: s.LiquidAssetFilters) -> Select[Any]:
    if f.q and (q := f.q.strip()):
        stmt = stmt.where(LiquidAsset.name.ilike(f"%{q}%") | LiquidAsset.security_id.ilike(f"%{q}%"))
    if classes := csv_values(f.asset_class):
        stmt = stmt.where(LiquidAsset.asset_class.in_(classes))
    if currencies := csv_values(f.currency_code):
        stmt = stmt.where(LiquidAsset.currency_code.in_(currencies))
    if f.issuer_counterparty_id:
        stmt = stmt.where(LiquidAsset.issuer_counterparty_id == f.issuer_counterparty_id)
    if f.encumbrance != "all":
        stmt = stmt.where(LiquidAsset.is_encumbered.is_(f.encumbrance == "encumbered"))
    return stmt


def liquidity_value(a: LiquidAsset) -> Decimal:
    return Decimal(0) if a.is_encumbered else a.market_value * (1 - a.haircut)


def _item(ctx: Context, a: LiquidAsset, issuer: str | None) -> s.LiquidAssetItem:
    return s.LiquidAssetItem(
        id=a.id,
        security_id=a.security_id,
        name=a.name,
        asset_class=a.asset_class,
        currency_code=a.currency_code,
        issuer_counterparty_id=a.issuer_counterparty_id,
        issuer_name=issuer,
        market_value=ctx.money(a.market_value, a.currency_code),
        haircut=a.haircut,
        liquidity_value=ctx.money(liquidity_value(a), a.currency_code),
        is_encumbered=a.is_encumbered,
        maturity_date=a.maturity_date,
        version=a.version,
    )


def _entity(db: Session, a: LiquidAsset) -> s.LiquidAsset:
    issuer = db.scalar(select(Counterparty.name).where(Counterparty.id == a.issuer_counterparty_id)) if a.issuer_counterparty_id else None
    return s.LiquidAsset(**(_item(context(db), a, issuer).model_dump() | audited_names(db, a)), is_synthetic=a.is_synthetic)


def list_assets(db: Session, f: s.LiquidAssetFilters) -> Page[s.LiquidAssetItem]:
    ctx = context(db)
    stmt, sorters = _query(ctx)
    page = paginate(db, apply_sort(_filtered(stmt, f), f.sort, sorters, "-liquidity_value", LiquidAsset.id), f.page, f.page_size)
    return Page(items=[_item(ctx, *row) for row in page.rows], total=page.total, page=page.page, page_size=page.page_size)


def get_asset(db: Session, id: uuid.UUID) -> s.LiquidAsset:
    return _entity(db, get_or_404(db, LiquidAsset, id, NOUN))


def summary(db: Session, f: s.LiquidAssetFilters) -> s.LiquidAssetSummary:
    ctx = context(db)
    stmt, _ = _query(ctx)
    rates = rates_table(ctx.business_date, ctx.base_currency)
    sub = _filtered(stmt, f).with_only_columns(LiquidAsset.id).subquery()
    mv = LiquidAsset.market_value * rates.c.rate
    buffer, free, encumbered, n = db.execute(
        select(
            func.coalesce(func.sum(LIQUIDITY_VALUE * rates.c.rate), 0),
            func.coalesce(func.sum(mv).filter(~LiquidAsset.is_encumbered), 0),
            func.coalesce(func.sum(mv).filter(LiquidAsset.is_encumbered), 0),
            func.count(),
        )
        .select_from(LiquidAsset)
        .join(sub, sub.c.id == LiquidAsset.id)
        .outerjoin(rates, rates.c.currency_code == LiquidAsset.currency_code)
    ).one()
    base = ctx.base_currency
    return s.LiquidAssetSummary(
        base_currency=base,
        liquidity_value=ctx.money(buffer, base),
        market_value_unencumbered=ctx.money(free, base),
        market_value_encumbered=ctx.money(encumbered, base),
        weighted_haircut=(1 - buffer / free).quantize(Decimal("0.0001")) if free else Decimal(0),
        positions=n,
    )


def _validate(db: Session, ctx: Context, t: dict[str, Any]) -> None:
    errors: list[FieldError] = []
    currency = db.get(Currency, t["currency_code"])
    if currency is None:
        errors.append(FieldError(field="currency_code", message="choose a currency"))
    elif decimal_places(t["market_value"]) > currency.minor_units:
        errors.append(FieldError(field="market_value", message=f"use at most {currency.minor_units} decimal places for {currency.code}"))
    if t["maturity_date"] <= ctx.business_date:
        errors.append(FieldError(field="maturity_date", message="must be after the business date"))
    if t["issuer_counterparty_id"] and db.get(Counterparty, t["issuer_counterparty_id"]) is None:
        errors.append(FieldError(field="issuer_counterparty_id", message="unknown counterparty"))
    raise_if(errors)


def create(db: Session, body: s.LiquidAssetInput, actor: User) -> s.LiquidAsset:
    terms = body.model_dump() | {"security_id": body.security_id.upper()}
    _validate(db, context(db), terms)
    assert_unique(
        db,
        LiquidAsset.security_id,
        terms["security_id"],
        None,
        "security_id",
        "This security is already in the buffer",
        case_insensitive=False,
    )
    row = LiquidAsset(**terms, created_by=actor.id, updated_by=actor.id)
    db.add(row)
    db.flush()
    audit.record(
        db, actor=actor, action=AuditAction.CREATE, entity_type=NOUN, entity_id=row.id, summary=f"Created {row.security_id} {row.name}"
    )
    db.commit()
    return _entity(db, row)


def update(db: Session, id: uuid.UUID, patch: s.LiquidAssetPatch, actor: User) -> s.LiquidAsset:
    row = get_or_404(db, LiquidAsset, id, NOUN)
    check_version(db, row, patch.version, NOUN)
    merged = {k: getattr(row, k) for k in FIELDS} | patch.model_dump(exclude={"version"}, exclude_unset=True)
    _validate(db, context(db), merged)
    apply_changes(db, row, merged, actor, NOUN, f"{row.security_id} {merged['name']}")
    return _entity(db, row)


def delete(db: Session, id: uuid.UUID, version: int, actor: User) -> None:
    row = get_or_404(db, LiquidAsset, id, NOUN)
    check_version(db, row, version, NOUN)
    label = f"{row.security_id} {row.name}"
    db.delete(row)
    audit.record(db, actor=actor, action=AuditAction.DELETE, entity_type=NOUN, entity_id=id, summary=f"Deleted {label}")
    db.commit()


def export_csv(db: Session, f: s.LiquidAssetFilters, actor: User) -> Response:
    ctx = context(db)
    stmt, sorters = _query(ctx)
    items = [
        _item(ctx, *row) for row in db.execute(apply_sort(_filtered(stmt, f), f.sort, sorters, "-liquidity_value", LiquidAsset.id)).all()
    ]
    response, count = csv_response(
        f"liquid_assets_{ctx.business_date}.csv",
        [
            "id",
            "security_id",
            "name",
            "asset_class",
            "currency_code",
            "issuer",
            "market_value",
            "haircut",
            "liquidity_value",
            "is_encumbered",
            "maturity_date",
        ],
        (
            [
                i.id,
                i.security_id,
                i.name,
                i.asset_class.value,
                i.currency_code,
                i.issuer_name,
                i.market_value,
                i.haircut,
                i.liquidity_value,
                i.is_encumbered,
                i.maturity_date,
            ]
            for i in items
        ),
    )
    audit.record(
        db, actor=actor, action=AuditAction.EXPORT, entity_type=NOUN, entity_id=None, summary=f"Exported {count} liquid assets (CSV)"
    )
    db.commit()
    return response
