"""FX rates, users, the audit log and reference lists. Shapes match frontend/src/api."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.security import PASSWORD_MIN_LENGTH
from app.models.enums import AuditAction, DayCount, FxRateSource, Role
from app.schemas.common import Audited, ListParams

# ---------- reference ----------


class CurrencyOut(BaseModel):
    code: str
    name: str
    minor_units: int
    day_count: DayCount


class CountryOut(BaseModel):
    code: str
    name: str
    risk_tier: int


# ---------- FX rates ----------


class FxLatest(BaseModel):
    currency_code: str
    rate_to_base: Decimal
    rate_date: date
    source: FxRateSource
    change_1d: Decimal | None
    change_30d: Decimal | None
    #: The last 30 rates, oldest first, for a sparkline.
    trend: list[Decimal]


class FxHistoryPoint(BaseModel):
    id: int
    rate_date: date
    rate_to_base: Decimal
    source: FxRateSource
    created_by: str | None
    created_at: datetime


class FxRateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    currency_code: str = Field(min_length=3, max_length=3)
    rate_date: date
    rate_to_base: Decimal = Field(gt=0, max_digits=18, decimal_places=8, description="Base-currency units per 1 unit")
    replace: bool = Field(default=False, description="Replace an existing rate for the same currency and date")


# ---------- users ----------


class UserFilters(ListParams):
    q: str | None = None
    role: str | None = None
    status: Literal["active", "inactive", "all"] = "all"


class UserItem(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    role: Role
    is_active: bool
    failed_login_count: int
    #: Set while the account is locked out; null otherwise.
    locked_until: datetime | None
    last_login_at: datetime | None
    version: int


class UserOut(UserItem, Audited):
    pass


class _UserFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @field_validator("full_name", "email", mode="before", check_fields=False)
    @classmethod
    def _strip(cls, v: str | None) -> str | None:
        return v.strip() if isinstance(v, str) else v


class UserCreate(_UserFields):
    email: str = Field(pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$", max_length=254)
    full_name: str = Field(min_length=2, max_length=120)
    role: Role
    password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=256)


class UserPatch(_UserFields):
    """The email is the sign-in name and stays fixed."""

    full_name: str | None = Field(default=None, min_length=2, max_length=120)
    role: Role | None = None
    is_active: bool | None = None
    version: int


# ---------- audit log ----------


class AuditFilters(BaseModel):
    actor: str | None = Field(default=None, description="Comma-separated user ids")
    action: str | None = None
    entity_type: str | None = None
    entity_id: str | None = None
    from_: date | None = Field(default=None, alias="from", description="Inclusive, on the UTC date of occurred_at")
    to: date | None = None
    cursor: str | None = Field(default=None, pattern=r"^[0-9]{1,18}$", description="next_cursor from the previous page; opaque to clients")
    limit: int = Field(default=50, ge=1, le=200)


class AuditEntry(BaseModel):
    id: int
    occurred_at: datetime
    actor_user_id: uuid.UUID | None
    actor_name: str | None
    action: AuditAction
    entity_type: str
    entity_id: str | None
    summary: str
    changes: dict[str, Any] | None
    request_id: str | None
    ip_address: str | None


class AuditPage(BaseModel):
    """Newest first. Pass next_cursor back as `cursor` for older entries; null at the end."""

    items: list[AuditEntry]
    next_cursor: str | None
