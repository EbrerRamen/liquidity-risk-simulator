"""Funding sources, liquid assets, cash accounts and currency exposures. Shapes match frontend/src/api."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.enums import AccountType, AssetClass, ExposureType, FundingType, Position
from app.schemas.common import Audited, ListParams


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @field_validator("name", "description", "security_id", mode="before", check_fields=False)
    @classmethod
    def _strip(cls, v: str | None) -> str | None:
        return v.strip() if isinstance(v, str) else v


Amount = Field(ge=0, max_digits=20, decimal_places=4)

# ---------- funding sources ----------


class FundingFilters(ListParams):
    q: str | None = None
    funding_type: str | None = None
    currency_code: str | None = None
    counterparty_id: str | None = None


class FundingItem(BaseModel):
    id: uuid.UUID
    name: str
    funding_type: FundingType
    currency_code: str
    counterparty_id: uuid.UUID | None
    counterparty_name: str | None
    available_amount: Decimal
    utilized_amount: Decimal
    #: Limit minus drawn for lines and facilities; null for deposit pools.
    headroom: Decimal | None
    utilization: Decimal | None
    maturity_date: date | None
    #: How it counts in liquidity (§5.5): deposits are funding; committed headroom only if facilities are included; the rest are memo items.
    liquidity_treatment: Literal["FUNDING", "HEADROOM_IF_INCLUDED", "MEMO"]
    version: int


class FundingSource(FundingItem, Audited):
    is_synthetic: bool


class FundingInput(_Input):
    name: str = Field(min_length=2, max_length=120)
    funding_type: FundingType
    currency_code: str = Field(min_length=3, max_length=3)
    counterparty_id: uuid.UUID | None = None
    available_amount: Decimal = Amount
    utilized_amount: Decimal = Amount
    maturity_date: date | None = None


class FundingPatch(_Input):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    funding_type: FundingType | None = None
    currency_code: str | None = Field(default=None, min_length=3, max_length=3)
    counterparty_id: uuid.UUID | None = None
    available_amount: Decimal | None = Field(default=None, ge=0, max_digits=20, decimal_places=4)
    utilized_amount: Decimal | None = Field(default=None, ge=0, max_digits=20, decimal_places=4)
    maturity_date: date | None = None
    version: int


class FundingSummary(BaseModel):
    base_currency: str
    total_funding: Decimal
    deposits: Decimal
    drawn_lines: Decimal
    deposit_share: Decimal
    committed_headroom: Decimal
    memo_capacity: Decimal
    sources: int


# ---------- liquid assets ----------


class LiquidAssetFilters(ListParams):
    q: str | None = None
    asset_class: str | None = None
    currency_code: str | None = None
    issuer_counterparty_id: uuid.UUID | None = None
    encumbrance: Literal["all", "unencumbered", "encumbered"] = "all"


class LiquidAssetItem(BaseModel):
    id: uuid.UUID
    security_id: str
    name: str
    asset_class: AssetClass
    currency_code: str
    issuer_counterparty_id: uuid.UUID | None
    issuer_name: str | None
    market_value: Decimal
    haircut: Decimal
    #: MV x (1 - haircut); zero when encumbered (§5.5).
    liquidity_value: Decimal
    is_encumbered: bool
    maturity_date: date
    version: int


class LiquidAsset(LiquidAssetItem, Audited):
    is_synthetic: bool


Haircut = Field(ge=0, lt=1, decimal_places=6, description="Fraction: 0.02 = 2%")


class LiquidAssetInput(_Input):
    security_id: str = Field(
        pattern=r"^[A-Za-z]{2}[A-Za-z0-9]{9}\d$", description="12 characters: 2 letters, 9 letters or digits, 1 check digit"
    )
    name: str = Field(min_length=2, max_length=200)
    asset_class: AssetClass
    currency_code: str = Field(min_length=3, max_length=3)
    issuer_counterparty_id: uuid.UUID | None = None
    market_value: Decimal = Amount
    haircut: Decimal = Haircut
    is_encumbered: bool = False
    maturity_date: date


class LiquidAssetPatch(_Input):
    """The security ID is fixed once created: it identifies the position."""

    name: str | None = Field(default=None, min_length=2, max_length=200)
    asset_class: AssetClass | None = None
    currency_code: str | None = Field(default=None, min_length=3, max_length=3)
    issuer_counterparty_id: uuid.UUID | None = None
    market_value: Decimal | None = Field(default=None, ge=0, max_digits=20, decimal_places=4)
    haircut: Decimal | None = Field(default=None, ge=0, lt=1, decimal_places=6)
    is_encumbered: bool | None = None
    maturity_date: date | None = None
    version: int


class LiquidAssetSummary(BaseModel):
    base_currency: str
    liquidity_value: Decimal
    market_value_unencumbered: Decimal
    market_value_encumbered: Decimal
    weighted_haircut: Decimal
    positions: int


# ---------- cash accounts ----------


class CashAccountFilters(ListParams):
    q: str | None = None
    currency_code: str | None = None


class CashAccountItem(BaseModel):
    id: uuid.UUID
    currency_code: str
    name: str
    account_type: AccountType
    opening_balance: Decimal
    opening_date: date
    #: Cash(T0): opening balance plus settled flows after the opening date (§5.5).
    current_balance: Decimal
    movement: Decimal
    current_balance_base: Decimal | None
    settled_flows: int
    version: int


class CashAccount(CashAccountItem, Audited):
    is_synthetic: bool


class CashAccountInput(_Input):
    currency_code: str = Field(min_length=3, max_length=3)
    name: str = Field(min_length=2, max_length=120)
    account_type: AccountType
    opening_balance: Decimal = Field(max_digits=20, decimal_places=4, description="Negative for an overdraft")
    opening_date: date


class CashAccountPatch(_Input):
    """The currency is the account's identity (one account per currency) and can't change."""

    name: str | None = Field(default=None, min_length=2, max_length=120)
    account_type: AccountType | None = None
    opening_balance: Decimal | None = Field(default=None, max_digits=20, decimal_places=4)
    opening_date: date | None = None
    version: int


# ---------- currency exposures ----------


class ExposureFilters(ListParams):
    q: str | None = None
    currency_code: str | None = None
    exposure_type: str | None = None
    position: str | None = None
    counterparty_id: uuid.UUID | None = None


class ExposureItem(BaseModel):
    id: uuid.UUID
    currency_code: str
    exposure_type: ExposureType
    position: Position
    exposure_amount: Decimal
    value_date: date | None
    counterparty_id: uuid.UUID | None
    counterparty_name: str | None
    description: str
    #: S_c(T0), computed at read time, never stored (A2). Null until the currency has a rate.
    rate: Decimal | None
    #: Signed base equivalent: long positive, short negative.
    base_equivalent: Decimal | None
    version: int


class CurrencyExposure(ExposureItem, Audited):
    is_synthetic: bool


class ExposureInput(_Input):
    currency_code: str = Field(min_length=3, max_length=3)
    exposure_type: ExposureType
    position: Position
    exposure_amount: Decimal = Field(gt=0, max_digits=20, decimal_places=4)
    value_date: date | None = None
    counterparty_id: uuid.UUID | None = None
    description: str = Field(min_length=3, max_length=200)


class ExposurePatch(_Input):
    currency_code: str | None = Field(default=None, min_length=3, max_length=3)
    exposure_type: ExposureType | None = None
    position: Position | None = None
    exposure_amount: Decimal | None = Field(default=None, gt=0, max_digits=20, decimal_places=4)
    value_date: date | None = None
    counterparty_id: uuid.UUID | None = None
    description: str | None = Field(default=None, min_length=3, max_length=200)
    version: int


class ExposureCurrency(BaseModel):
    currency_code: str
    long: Decimal
    short: Decimal
    net: Decimal
    net_base: Decimal | None


class ExposureSummary(BaseModel):
    """Net manual position per currency. Not the full NOP, which also needs deals, cash and securities (§5.11)."""

    base_currency: str
    as_of: date
    items: list[ExposureCurrency]
    gross_base: Decimal
    net_base: Decimal
