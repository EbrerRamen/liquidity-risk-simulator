"""The settings row: simulation business date, minimum buffer, facilities default (A8, §5.8)."""

from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import __version__
from app.core.errors import Conflict, FieldError, ValidationFailed
from app.models import AppSettings, CashAccount, CashFlow, CounterpartyRatingHistory, Currency, FxRate, MoneyMarketDeal, User
from app.models.enums import AuditAction, CashFlowStatus
from app.schemas.system import AppSettingsOut, AppSettingsPatch, SystemInfo
from app.services import audit

SETTINGS_ID = 1


def _row(db: Session, *, for_update: bool = False) -> AppSettings:
    stmt = select(AppSettings).where(AppSettings.id == SETTINGS_ID)
    row = db.scalar(stmt.with_for_update() if for_update else stmt)
    if row is None:  # the initial migration creates it
        raise RuntimeError("app_settings has no row; run `alembic upgrade head`")
    return row


def latest_activity(db: Session) -> tuple[date, str] | None:
    """The latest date with recorded activity, and what it is. The business date can't move before it."""
    candidates = [
        (select(func.max(CashFlow.actual_date)).where(CashFlow.status == CashFlowStatus.SETTLED), "a settled cash flow"),
        (select(func.max(MoneyMarketDeal.deal_date)), "a deal booking"),
        (select(func.max(FxRate.rate_date)), "an FX rate"),
        (select(func.max(CounterpartyRatingHistory.effective_date)), "a rating change"),
        (select(func.max(CashAccount.opening_date)), "a cash account opening balance"),
    ]
    found = [(d, what) for stmt, what in candidates if (d := db.scalar(stmt)) is not None]
    return max(found, key=lambda x: x[0]) if found else None


def _quantize(amount: Decimal, minor_units: int) -> Decimal:
    return amount.quantize(Decimal(1).scaleb(-minor_units))


def _out(db: Session, row: AppSettings) -> AppSettingsOut:
    minor_units = db.scalar(select(Currency.minor_units).where(Currency.code == row.base_currency)) or 2
    floor = latest_activity(db)
    return AppSettingsOut(
        business_date=row.business_date,
        base_currency=row.base_currency,
        min_liquidity_buffer=_quantize(row.min_liquidity_buffer, minor_units),
        include_facilities_default=row.include_facilities_default,
        earliest_business_date=floor[0] if floor else None,
        version=row.version,
        updated_at=row.updated_at,
        updated_by=db.scalar(select(User.full_name).where(User.id == row.updated_by)) if row.updated_by else None,
    )


def info(db: Session) -> SystemInfo:
    row = _row(db)
    return SystemInfo(
        version=__version__, business_date=row.business_date, base_currency=row.base_currency, synthetic=True, llm_available=False
    )


def get_settings(db: Session) -> AppSettingsOut:
    return _out(db, _row(db))


def _describe(changes: audit.Changes) -> str:
    parts: list[str] = []
    if "business_date" in changes:
        before, after = changes["business_date"]
        parts.append(f"moved the business date from {before:%d %b %Y} to {after:%d %b %Y}")
    if "min_liquidity_buffer" in changes:
        parts.append("changed the minimum liquidity buffer")
    if "include_facilities_default" in changes:
        parts.append(f"{'included' if changes['include_facilities_default'][1] else 'excluded'} committed facilities by default")
    text = "; ".join(parts)
    return text[0].upper() + text[1:]


def update_settings(db: Session, patch: AppSettingsPatch, actor: User) -> AppSettingsOut:
    row = _row(db, for_update=True)
    if patch.version != row.version:
        who = db.scalar(select(User.full_name).where(User.id == row.updated_by)) if row.updated_by else None
        raise Conflict(f"The settings were changed{f' by {who}' if who else ''} after you opened them.")

    errors: list[FieldError] = []
    if patch.business_date is not None and patch.business_date != row.business_date:
        floor = latest_activity(db)
        if patch.business_date.isoweekday() > 5:
            errors.append(FieldError(field="business_date", message=f"{patch.business_date:%d %b %Y} is a weekend; choose a business day"))
        elif floor and patch.business_date < floor[0]:
            errors.append(FieldError(field="business_date", message=f"can't be before {floor[0]:%d %b %Y}, when {floor[1]} is recorded"))
    if errors:
        raise ValidationFailed("; ".join(f"{e.field} {e.message}" for e in errors), errors=errors)

    requested = patch.model_dump(exclude={"version"}, exclude_none=True)
    changes = audit.diff({k: getattr(row, k) for k in requested}, requested)
    if changes:
        for field, (_, value) in changes.items():
            setattr(row, field, value)
        row.updated_by = actor.id
        audit.record(
            db,
            actor=actor,
            action=AuditAction.UPDATE,
            entity_type="settings",
            entity_id=SETTINGS_ID,
            summary=_describe(changes),
            changes=changes,
        )
        db.commit()
        db.refresh(row)
    return _out(db, row)
