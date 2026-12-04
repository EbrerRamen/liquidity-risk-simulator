"""Balance-sheet positions behind opening liquidity and FX exposure (§3.2, §5.5, A1-A3)."""

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKey, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import CURRENCY_CODE, RATIO, AuditedMixin, Base, SyntheticMixin, str_enum, uuid_pk
from app.models.enums import AccountType, AssetClass, ExposureType, FundingType, Position


class CashAccount(AuditedMixin, SyntheticMixin, Base):
    """One per currency: its opening balance anchors Cash(T0) (§5.5)."""

    __tablename__ = "cash_accounts"

    id: Mapped[uuid.UUID] = uuid_pk()
    currency_code: Mapped[str] = mapped_column(CURRENCY_CODE, ForeignKey("currencies.code", ondelete="RESTRICT"), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    account_type: Mapped[AccountType] = mapped_column(str_enum(AccountType, "account_type"))
    #: Balance at the end of opening_date; negative for an overdraft.
    opening_balance: Mapped[Decimal]
    opening_date: Mapped[date]


class FundingSource(AuditedMixin, SyntheticMixin, Base):
    """Deposit pools and facilities. For deposits available = utilized = balance (A3)."""

    __tablename__ = "funding_sources"
    __table_args__ = (CheckConstraint("utilized_amount >= 0 AND utilized_amount <= available_amount", name="utilization_range"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(200), unique=True)
    funding_type: Mapped[FundingType] = mapped_column(str_enum(FundingType, "funding_type"), index=True)
    currency_code: Mapped[str] = mapped_column(CURRENCY_CODE, ForeignKey("currencies.code", ondelete="RESTRICT"))
    counterparty_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("counterparties.id", ondelete="RESTRICT"), index=True)
    #: The limit for a line, or the balance for a deposit pool.
    available_amount: Mapped[Decimal]
    utilized_amount: Mapped[Decimal]
    maturity_date: Mapped[date | None]


class LiquidAsset(AuditedMixin, SyntheticMixin, Base):
    """The securities buffer: unencumbered value after haircut counts as liquidity (§5.5)."""

    __tablename__ = "liquid_assets"
    __table_args__ = (
        CheckConstraint("market_value >= 0", name="market_value_non_negative"),
        CheckConstraint("haircut >= 0 AND haircut < 1", name="haircut_range"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    security_id: Mapped[str] = mapped_column(String(32), unique=True)  # synthetic ISIN-like
    name: Mapped[str] = mapped_column(String(200))
    asset_class: Mapped[AssetClass] = mapped_column(str_enum(AssetClass, "asset_class"))
    currency_code: Mapped[str] = mapped_column(CURRENCY_CODE, ForeignKey("currencies.code", ondelete="RESTRICT"), index=True)
    issuer_counterparty_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("counterparties.id", ondelete="RESTRICT"), index=True)
    market_value: Mapped[Decimal]
    haircut: Mapped[Decimal] = mapped_column(RATIO)
    is_encumbered: Mapped[bool] = mapped_column(server_default=text("false"))
    maturity_date: Mapped[date]


class CurrencyExposure(AuditedMixin, SyntheticMixin, Base):
    """FX positions not captured elsewhere; rates and base equivalents are computed at read time (A2)."""

    __tablename__ = "currency_exposures"
    __table_args__ = (CheckConstraint("exposure_amount > 0", name="exposure_amount_positive"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    currency_code: Mapped[str] = mapped_column(CURRENCY_CODE, ForeignKey("currencies.code", ondelete="RESTRICT"))
    exposure_type: Mapped[ExposureType] = mapped_column(str_enum(ExposureType, "exposure_type"))
    position: Mapped[Position] = mapped_column(str_enum(Position, "position"))
    #: In the exposure's currency; `position` gives the sign.
    exposure_amount: Mapped[Decimal]
    value_date: Mapped[date | None]
    counterparty_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("counterparties.id", ondelete="RESTRICT"))
    description: Mapped[str] = mapped_column(String(500))
