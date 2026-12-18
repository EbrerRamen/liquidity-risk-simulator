"""Helpers every resource service shares: context, paging, sorting, FX, versions, CSV (TECHNICAL_PLAN §4.1)."""

import csv
import io
import math
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import Response
from sqlalchemy import CHAR, Numeric, Select, Subquery, func, literal, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from app.core.errors import Conflict, FieldError, NotFound, ValidationFailed
from app.models import AppSettings, Currency, FxRate, User

# ---------- business context ----------


@dataclass(frozen=True)
class Context:
    """What every calculation needs from the settings row: T0 and the base currency (A8)."""

    business_date: date
    base_currency: str
    minor_units: Mapping[str, int]

    def quantum(self, currency: str) -> Decimal:
        return Decimal(1).scaleb(-self.minor_units.get(currency, 2))

    def money(self, amount: Decimal, currency: str) -> Decimal:
        return amount.quantize(self.quantum(currency))


def context(db: Session) -> Context:
    row = db.get_one(AppSettings, 1)
    units = dict(db.execute(select(Currency.code, Currency.minor_units)).all())
    return Context(business_date=row.business_date, base_currency=row.base_currency, minor_units=units)


# ---------- FX ----------


def rates_table(as_of: date, base_currency: str) -> Subquery:
    """(currency_code, rate): the latest rate on or before `as_of` per currency, plus 1 for the base (§5.2, C5)."""
    latest = (
        select(FxRate.currency_code, FxRate.rate_to_base.label("rate"))
        .where(FxRate.rate_date <= as_of)
        .ext(distinct_on(FxRate.currency_code))
        .order_by(FxRate.currency_code, FxRate.rate_date.desc())
        .subquery()
    )
    base = select(literal(base_currency, CHAR(3)).label("currency_code"), literal(Decimal(1), Numeric(18, 8)).label("rate"))
    return select(latest.c.currency_code, latest.c.rate).union_all(base).subquery("rates")


def rates_at(db: Session, ctx: Context) -> dict[str, Decimal]:
    t = rates_table(ctx.business_date, ctx.base_currency)
    return dict(db.execute(select(t.c.currency_code, t.c.rate)).all())


def to_base(amount: Decimal, currency: str, rates: Mapping[str, Decimal], ctx: Context) -> Decimal | None:
    """Base-currency equivalent at S_c(T0), or None while the currency has no rate yet."""
    rate = rates.get(currency)
    return None if rate is None else ctx.money(amount * rate, ctx.base_currency)


# ---------- paging and sorting ----------


def apply_sort(stmt: Select[Any], raw: str | None, allowed: Mapping[str, Any], default: str, tiebreak: Any) -> Select[Any]:
    """Sort by allow-listed fields only; an unknown field is a 422 (§4.1). Ties break on the id, so pages are stable."""
    order = []
    for part in (raw or default).split(","):
        if not part:
            continue
        desc = part.startswith("-")
        name = part.lstrip("-")
        column = allowed.get(name)
        if column is None:
            raise ValidationFailed(f'Cannot sort by "{name}".', errors=[FieldError(field="sort", message=f"allowed: {', '.join(allowed)}")])
        order.append(column.desc().nulls_last() if desc else column.asc().nulls_last())
    return stmt.order_by(*order, tiebreak)


@dataclass(frozen=True)
class PageOf:
    rows: Sequence[Any]
    total: int
    page: int
    page_size: int


def paginate(db: Session, stmt: Select[Any], page: int, page_size: int) -> PageOf:
    """One page. A page past the end clamps to the last one, so a shrinking list never shows an empty page."""
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    last = max(1, math.ceil(total / page_size))
    page = min(page, last)
    rows = db.execute(stmt.limit(page_size).offset((page - 1) * page_size)).all()
    return PageOf(rows=rows, total=total, page=page, page_size=page_size)


# ---------- records ----------


def get_or_404[M](db: Session, model: type[M], id: uuid.UUID, noun: str) -> M:
    row = db.get(model, id)
    if row is None:
        raise NotFound(f"This {noun} doesn't exist or was deleted.")
    return row


def user_names(db: Session, *ids: uuid.UUID | None) -> dict[uuid.UUID, str]:
    wanted = {i for i in ids if i is not None}
    if not wanted:
        return {}
    return dict(db.execute(select(User.id, User.full_name).where(User.id.in_(wanted))).all())


def check_version(db: Session, row: Any, version: int, noun: str) -> None:
    """Optimistic locking (§4.1): the client must have seen the current version."""
    if row.version != version:
        who = user_names(db, row.updated_by).get(row.updated_by) if row.updated_by else None
        raise Conflict(f"This {noun} was updated{f' by {who}' if who else ''} after you opened it.")


def raise_if(errors: list[FieldError]) -> None:
    if errors:
        raise ValidationFailed("; ".join(f"{e.field} {e.message}" for e in errors), errors=errors)


def decimal_places(value: Decimal) -> int:
    exponent = value.normalize().as_tuple().exponent
    return max(0, -exponent) if isinstance(exponent, int) else 0


# ---------- CSV ----------

_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _cell(value: object) -> str:
    if value is None:
        return ""
    text = str(value)
    # CSV injection guard: text a spreadsheet would run as a formula. Numbers keep their minus sign.
    if isinstance(value, str) and text.startswith(_FORMULA_START):
        return "'" + text
    return text


def csv_response(filename: str, header: Sequence[str], rows: Iterable[Sequence[object]]) -> tuple[Response, int]:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")  # RFC 4180
    writer.writerow(header)
    count = 0
    for row in rows:
        writer.writerow([_cell(v) for v in row])
        count += 1
    response = Response(
        content=buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "X-Row-Count": str(count)},
    )
    return response, count


def assert_unique(
    db: Session, column: Any, value: str, except_id: uuid.UUID | None, field: str, message: str, *, case_insensitive: bool = True
) -> None:
    """409 duplicate with a field error when another row already has this value."""
    stmt = select(column).where((func.lower(column) == value.lower()) if case_insensitive else (column == value))
    if except_id is not None:
        stmt = stmt.where(column.class_.id != except_id)
    if db.scalar(stmt.limit(1)) is not None:
        raise Conflict(message, slug="duplicate", title="Already exists", errors=[FieldError(field=field, message=message)])


def apply_changes(db: Session, row: Any, requested: dict[str, Any], actor: User, noun: str, label: str) -> bool:
    """Set the changed fields, record the diff in the audit log and commit. False when nothing changed."""
    from app.models.enums import AuditAction
    from app.services import audit

    changes = audit.diff({k: getattr(row, k) for k in requested}, requested)
    if not changes:
        return False
    for field, (_, value) in changes.items():
        setattr(row, field, value)
    row.updated_by = actor.id
    db.flush()
    audit.record(
        db, actor=actor, action=AuditAction.UPDATE, entity_type=noun, entity_id=row.id, summary=f"Updated {label}", changes=changes
    )
    db.commit()
    db.refresh(row)
    return True


def audited_names(db: Session, row: Any) -> dict[str, Any]:
    """The Audited fields of a response, with names for the authors."""
    names = user_names(db, row.created_by, row.updated_by)
    return {
        "version": row.version,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
        "created_by": names.get(row.created_by) if row.created_by else None,
        "updated_by": names.get(row.updated_by) if row.updated_by else None,
    }
