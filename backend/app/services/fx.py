"""FX rates (TECHNICAL_PLAN §4.3, C5): history, the as-of snapshot, manual entry. One rate per currency per day."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.calendar import is_business_day
from app.core.errors import Conflict, FieldError, NotFound
from app.models import Currency, FxRate, User
from app.models.enums import AuditAction, FxRateSource
from app.schemas import admin as s
from app.services import audit
from app.services.common import context, raise_if, user_names

NOUN = "fx rate"
TREND_POINTS = 30


def _change(now: Decimal, then: Decimal | None) -> Decimal | None:
    return (now / then - 1).quantize(Decimal("0.000001")) if then else None


def latest(db: Session, as_of: date | None) -> list[s.FxLatest]:
    """One row per non-base currency with rates on or before `as_of` (default: the business date)."""
    ctx = context(db)
    as_of = as_of or ctx.business_date
    out = []
    for code in db.scalars(select(Currency.code).where(Currency.code != ctx.base_currency).order_by(Currency.code)):
        recent = db.execute(
            select(FxRate.rate_date, FxRate.rate_to_base, FxRate.source)
            .where(FxRate.currency_code == code, FxRate.rate_date <= as_of)
            .order_by(FxRate.rate_date.desc())
            .limit(TREND_POINTS)
        ).all()
        if not recent:
            continue
        last_date, last_rate, last_source = recent[0]
        month_ago = db.scalar(
            select(FxRate.rate_to_base)
            .where(FxRate.currency_code == code, FxRate.rate_date <= as_of - timedelta(days=30))
            .order_by(FxRate.rate_date.desc())
            .limit(1)
        )
        out.append(
            s.FxLatest(
                currency_code=code,
                rate_to_base=last_rate,
                rate_date=last_date,
                source=last_source,
                change_1d=_change(last_rate, recent[1][1] if len(recent) > 1 else None),
                change_30d=_change(last_rate, month_ago),
                trend=[rate for _, rate, _ in reversed(recent)],
            )
        )
    return out


def _point(db: Session, r: FxRate) -> s.FxHistoryPoint:
    name = user_names(db, r.created_by).get(r.created_by) if r.created_by else None
    return s.FxHistoryPoint(
        id=r.id, rate_date=r.rate_date, rate_to_base=r.rate_to_base, source=r.source, created_by=name, created_at=r.created_at
    )


def history(db: Session, currency_code: str, from_: date | None, to: date | None) -> list[s.FxHistoryPoint]:
    stmt = select(FxRate).where(FxRate.currency_code == currency_code)
    if from_:
        stmt = stmt.where(FxRate.rate_date >= from_)
    if to:
        stmt = stmt.where(FxRate.rate_date <= to)
    return [_point(db, r) for r in db.scalars(stmt.order_by(FxRate.rate_date.desc()))]


def create(db: Session, body: s.FxRateInput, actor: User) -> s.FxHistoryPoint:
    ctx = context(db)
    errors: list[FieldError] = []
    if db.get(Currency, body.currency_code) is None or body.currency_code == ctx.base_currency:
        errors.append(FieldError(field="currency_code", message=f"choose a currency other than the base ({ctx.base_currency})"))
    if body.rate_date > ctx.business_date:
        errors.append(FieldError(field="rate_date", message=f"can't be after the business date ({ctx.business_date:%d %b %Y})"))
    elif not is_business_day(body.rate_date):
        errors.append(FieldError(field="rate_date", message="rates are recorded for business days only"))
    raise_if(errors)

    existing = db.scalar(
        select(FxRate).where(FxRate.currency_code == body.currency_code, FxRate.rate_date == body.rate_date).with_for_update()
    )
    if existing and not body.replace:
        message = (
            f"A {existing.source.value.lower()} rate of {existing.rate_to_base.normalize()} already exists for this date. "
            'Tick "Replace" to override it.'
        )
        raise Conflict(
            f"A {body.currency_code} rate for {body.rate_date:%d %b %Y} already exists.",
            slug="duplicate",
            title="Rate already recorded",
            errors=[FieldError(field="rate_date", message=message)],
        )
    rate = body.rate_to_base.quantize(Decimal("0.00000001"))
    if existing:
        before = existing.rate_to_base
        existing.rate_to_base, existing.source, existing.created_by, existing.created_at = (
            rate,
            FxRateSource.MANUAL,
            actor.id,
            datetime.now(UTC),
        )
        row = existing
        summary = f"Replaced {body.currency_code} rate for {body.rate_date}: {before} → {rate}"
        action = AuditAction.UPDATE
    else:
        row = FxRate(
            currency_code=body.currency_code, rate_date=body.rate_date, rate_to_base=rate, source=FxRateSource.MANUAL, created_by=actor.id
        )
        db.add(row)
        summary = f"Recorded {body.currency_code} rate {rate} for {body.rate_date}"
        action = AuditAction.CREATE
    db.flush()
    audit.record(db, actor=actor, action=action, entity_type=NOUN, entity_id=row.id, summary=summary)
    db.commit()
    db.refresh(row)
    return _point(db, row)


def delete(db: Session, id: int, actor: User) -> None:
    """Admins only, manual rates only: generated history is immutable."""
    row = db.get(FxRate, id)
    if row is None:
        raise NotFound("This rate no longer exists.")
    if row.source is not FxRateSource.MANUAL:
        raise Conflict("Only manually entered rates can be deleted.", slug="in-use", title="Generated rate")
    summary = f"Deleted manual {row.currency_code} rate for {row.rate_date}"
    db.delete(row)
    audit.record(db, actor=actor, action=AuditAction.DELETE, entity_type=NOUN, entity_id=id, summary=summary)
    db.commit()
