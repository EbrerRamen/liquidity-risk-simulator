"""Cash-flow bodies. Shapes match frontend/src/api/cashFlows.ts."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import CashFlowCategory, CashFlowSource, CashFlowStatus, FlowDirection
from app.schemas.common import Audited, ListParams

View = Literal["upcoming", "overdue", "settled", "all"]


class CashFlowFilters(ListParams):
    q: str | None = None
    view: View = "upcoming"
    direction: str | None = None
    status: str | None = None
    category: str | None = None
    source: str | None = None
    currency_code: str | None = None
    counterparty_id: str | None = None
    deal_id: uuid.UUID | None = None
    expected_from: date | None = None
    expected_to: date | None = None


class CashFlowItem(BaseModel):
    id: uuid.UUID
    transaction_reference: str
    deal_id: uuid.UUID | None
    deal_reference: str | None
    counterparty_id: uuid.UUID | None
    counterparty_name: str | None
    currency_code: str
    direction: FlowDirection
    category: CashFlowCategory
    source: CashFlowSource
    amount: Decimal
    expected_date: date
    settled_amount: Decimal | None
    actual_date: date | None
    status: CashFlowStatus
    #: Projected but past its expected date (§5.4). Derived from the business date, never stored.
    overdue: bool
    version: int


class Actions(BaseModel):
    """What the caller could do to this flow, given its state and the caller's role."""

    settle: bool
    fail: bool
    edit: bool
    cancel: bool
    delete: bool


class CashFlow(CashFlowItem, Audited):
    note: str | None
    amount_base: Decimal | None = Field(description="Base-currency equivalent; null until the currency has an FX rate")
    is_synthetic: bool
    actions: Actions


#: Principal and interest only come from deal schedules.
MANUAL_CATEGORIES = tuple(c for c in CashFlowCategory if c not in (CashFlowCategory.PRINCIPAL, CashFlowCategory.INTEREST))


class CashFlowInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    direction: FlowDirection
    category: CashFlowCategory
    currency_code: str = Field(min_length=3, max_length=3)
    amount: Decimal = Field(gt=0, max_digits=20, decimal_places=4)
    expected_date: date
    counterparty_id: uuid.UUID | None = None


class CashFlowPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    direction: FlowDirection | None = None
    category: CashFlowCategory | None = None
    currency_code: str | None = Field(default=None, min_length=3, max_length=3)
    amount: Decimal | None = Field(default=None, gt=0, max_digits=20, decimal_places=4)
    expected_date: date | None = None
    counterparty_id: uuid.UUID | None = None
    version: int


class SettleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int
    actual_date: date
    settled_amount: Decimal = Field(ge=0, max_digits=20, decimal_places=4)
    note: str | None = Field(default=None, max_length=2000)


class FailInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int
    note: str = Field(max_length=2000)


class Totals(BaseModel):
    count: int
    inflows: Decimal
    outflows: Decimal


class CashFlowSummary(BaseModel):
    base_currency: str
    as_of: date
    settled_since: date
    upcoming: Totals
    overdue: Totals
    settled: Totals
