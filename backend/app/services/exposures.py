"""Manual currency exposures (TECHNICAL_PLAN §4.3, A2): rate and base equivalent are computed at read time."""

import uuid
from decimal import Decimal
from typing import Any

from fastapi import Response
from sqlalchemy import Select, case, select
from sqlalchemy.orm import Session

from app.core.errors import FieldError
from app.models import Counterparty, Currency, CurrencyExposure, User
from app.models.enums import AuditAction, ExposureType, Position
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
    rates_at,
    rates_table,
)

NOUN = "currency exposure"
FIELDS = ("currency_code", "exposure_type", "position", "exposure_amount", "value_date", "counterparty_id", "description")
SIGNED = case((CurrencyExposure.position == Position.LONG, CurrencyExposure.exposure_amount), else_=-CurrencyExposure.exposure_amount)


def _label(position: Position, currency_code: str, exposure_type: ExposureType) -> str:
    return f"{position.value} {currency_code} {exposure_type.value}"


def _query(ctx: Context) -> tuple[Select[Any], dict[str, Any]]:
    rates = rates_table(ctx.business_date, ctx.base_currency)
    stmt = (
        select(CurrencyExposure, Counterparty.name, rates.c.rate)
        .outerjoin(Counterparty, Counterparty.id == CurrencyExposure.counterparty_id)
        .outerjoin(rates, rates.c.currency_code == CurrencyExposure.currency_code)
    )
    sorters = {
        "currency_code": CurrencyExposure.currency_code,
        "exposure_type": case({t: i for i, t in enumerate(ExposureType)}, value=CurrencyExposure.exposure_type),
        "position": CurrencyExposure.position,
        "exposure_amount": CurrencyExposure.exposure_amount * rates.c.rate,
        "base_equivalent": SIGNED * rates.c.rate,
        "value_date": CurrencyExposure.value_date,
    }
    return stmt, sorters


def _filtered(stmt: Select[Any], f: s.ExposureFilters) -> Select[Any]:
    if f.q and (q := f.q.strip()):
        stmt = stmt.where(CurrencyExposure.description.ilike(f"%{q}%") | Counterparty.name.ilike(f"%{q}%"))
    for column, raw in (
        (CurrencyExposure.currency_code, f.currency_code),
        (CurrencyExposure.exposure_type, f.exposure_type),
        (CurrencyExposure.position, f.position),
    ):
        if values := csv_values(raw):
            stmt = stmt.where(column.in_(values))
    if f.counterparty_id:
        stmt = stmt.where(CurrencyExposure.counterparty_id == f.counterparty_id)
    return stmt


def _item(ctx: Context, e: CurrencyExposure, counterparty_name: str | None, rate: Decimal | None) -> s.ExposureItem:
    signed = e.exposure_amount if e.position is Position.LONG else -e.exposure_amount
    return s.ExposureItem(
        id=e.id,
        currency_code=e.currency_code,
        exposure_type=e.exposure_type,
        position=e.position,
        exposure_amount=ctx.money(e.exposure_amount, e.currency_code),
        value_date=e.value_date,
        counterparty_id=e.counterparty_id,
        counterparty_name=counterparty_name,
        description=e.description,
        rate=rate,
        base_equivalent=ctx.money(signed * rate, ctx.base_currency) if rate is not None else None,
        version=e.version,
    )


def _entity(db: Session, e: CurrencyExposure) -> s.CurrencyExposure:
    ctx = context(db)
    name = db.scalar(select(Counterparty.name).where(Counterparty.id == e.counterparty_id)) if e.counterparty_id else None
    rate = rates_at(db, ctx).get(e.currency_code)
    return s.CurrencyExposure(**(_item(ctx, e, name, rate).model_dump() | audited_names(db, e)), is_synthetic=e.is_synthetic)


def list_exposures(db: Session, f: s.ExposureFilters) -> Page[s.ExposureItem]:
    ctx = context(db)
    stmt, sorters = _query(ctx)
    page = paginate(
        db, apply_sort(_filtered(stmt, f), f.sort, sorters, "currency_code,value_date", CurrencyExposure.id), f.page, f.page_size
    )
    return Page(items=[_item(ctx, *row) for row in page.rows], total=page.total, page=page.page, page_size=page.page_size)


def get_exposure(db: Session, id: uuid.UUID) -> s.CurrencyExposure:
    return _entity(db, get_or_404(db, CurrencyExposure, id, NOUN))


def summary(db: Session, f: s.ExposureFilters) -> s.ExposureSummary:
    ctx = context(db)
    stmt, _ = _query(ctx)
    base = ctx.base_currency
    by: dict[str, dict[str, Decimal]] = {}
    rates: dict[str, Decimal | None] = {}
    gross = net = Decimal(0)
    for e, _, rate in db.execute(_filtered(stmt, f)).all():
        side = by.setdefault(e.currency_code, {"long": Decimal(0), "short": Decimal(0)})
        side["long" if e.position is Position.LONG else "short"] += e.exposure_amount
        rates[e.currency_code] = rate
        if rate is not None:
            signed = (e.exposure_amount if e.position is Position.LONG else -e.exposure_amount) * rate
            gross += abs(signed)
            net += signed
    items = []
    for ccy, side in by.items():
        delta = side["long"] - side["short"]
        rate = rates[ccy]
        items.append(
            s.ExposureCurrency(
                currency_code=ccy,
                long=ctx.money(side["long"], ccy),
                short=ctx.money(side["short"], ccy),
                net=ctx.money(delta, ccy),
                net_base=ctx.money(delta * rate, base) if rate is not None else None,
            )
        )
    items.sort(key=lambda i: abs(i.net_base or Decimal(0)), reverse=True)
    return s.ExposureSummary(
        base_currency=base, as_of=ctx.business_date, items=items, gross_base=ctx.money(gross, base), net_base=ctx.money(net, base)
    )


def _validate(db: Session, ctx: Context, t: dict[str, Any]) -> None:
    errors: list[FieldError] = []
    currency = db.get(Currency, t["currency_code"])
    if currency is None:
        errors.append(FieldError(field="currency_code", message="choose a currency"))
    elif currency.code == ctx.base_currency:
        errors.append(FieldError(field="currency_code", message=f"{ctx.base_currency} is the base currency, so it carries no FX exposure"))
    elif decimal_places(t["exposure_amount"]) > currency.minor_units:
        errors.append(FieldError(field="exposure_amount", message=f"use at most {currency.minor_units} decimal places for {currency.code}"))
    if t["exposure_type"] in (ExposureType.FX_SPOT, ExposureType.FX_FORWARD) and not t["value_date"]:
        errors.append(FieldError(field="value_date", message="spot and forward positions need a value date"))
    elif t["value_date"] and t["value_date"] <= ctx.business_date:
        errors.append(FieldError(field="value_date", message="must be after the business date"))
    if t["counterparty_id"] and db.get(Counterparty, t["counterparty_id"]) is None:
        errors.append(FieldError(field="counterparty_id", message="unknown counterparty"))
    raise_if(errors)


def create(db: Session, body: s.ExposureInput, actor: User) -> s.CurrencyExposure:
    terms = body.model_dump()
    _validate(db, context(db), terms)
    row = CurrencyExposure(**terms, created_by=actor.id, updated_by=actor.id)
    db.add(row)
    db.flush()
    audit.record(
        db,
        actor=actor,
        action=AuditAction.CREATE,
        entity_type=NOUN,
        entity_id=row.id,
        summary=f"Created {_label(row.position, row.currency_code, row.exposure_type)}",
    )
    db.commit()
    return _entity(db, row)


def update(db: Session, id: uuid.UUID, patch: s.ExposurePatch, actor: User) -> s.CurrencyExposure:
    row = get_or_404(db, CurrencyExposure, id, NOUN)
    check_version(db, row, patch.version, NOUN)
    merged = {k: getattr(row, k) for k in FIELDS} | patch.model_dump(exclude={"version"}, exclude_unset=True)
    _validate(db, context(db), merged)
    apply_changes(db, row, merged, actor, NOUN, _label(merged["position"], merged["currency_code"], merged["exposure_type"]))
    return _entity(db, row)


def delete(db: Session, id: uuid.UUID, version: int, actor: User) -> None:
    """Closing a position. Analysts may do this: it's routine, unlike deleting master data."""
    row = get_or_404(db, CurrencyExposure, id, NOUN)
    check_version(db, row, version, NOUN)
    label = _label(row.position, row.currency_code, row.exposure_type)
    db.delete(row)
    audit.record(db, actor=actor, action=AuditAction.DELETE, entity_type=NOUN, entity_id=id, summary=f"Deleted {label}")
    db.commit()


def export_csv(db: Session, f: s.ExposureFilters, actor: User) -> Response:
    ctx = context(db)
    stmt, sorters = _query(ctx)
    items = [
        _item(ctx, *row)
        for row in db.execute(apply_sort(_filtered(stmt, f), f.sort, sorters, "currency_code,value_date", CurrencyExposure.id)).all()
    ]
    response, count = csv_response(
        f"currency_exposures_{ctx.business_date}.csv",
        [
            "id",
            "currency_code",
            "exposure_type",
            "position",
            "exposure_amount",
            "value_date",
            "counterparty",
            "description",
            "rate_to_base",
            "base_equivalent",
        ],
        (
            [
                i.id,
                i.currency_code,
                i.exposure_type.value,
                i.position.value,
                i.exposure_amount,
                i.value_date,
                i.counterparty_name,
                i.description,
                i.rate,
                i.base_equivalent,
            ]
            for i in items
        ),
    )
    audit.record(
        db, actor=actor, action=AuditAction.EXPORT, entity_type=NOUN, entity_id=None, summary=f"Exported {count} currency exposures (CSV)"
    )
    db.commit()
    return response
