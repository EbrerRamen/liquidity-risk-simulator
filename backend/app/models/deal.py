"""Money-market deals (§3.2). Cancelled, never deleted; their schedules live in cash_flows."""

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import CURRENCY_CODE, INTEREST_RATE, AuditedMixin, Base, SyntheticMixin, str_enum, uuid_pk
from app.models.enums import DayCount, DealDirection, DealStatus, DealType, InterestFrequency


class MoneyMarketDeal(AuditedMixin, SyntheticMixin, Base):
    __tablename__ = "money_market_deals"
    __table_args__ = (
        CheckConstraint("principal > 0", name="principal_positive"),
        CheckConstraint("value_date >= deal_date", name="value_after_deal_date"),
        CheckConstraint("maturity_date > value_date", name="maturity_after_value_date"),
        CheckConstraint("interest_rate BETWEEN -0.10 AND 1.0", name="interest_rate_range"),
        Index(None, "currency_code", "maturity_date"),
        Index(
            "ix_money_market_deals_reference_trgm",
            "deal_reference",
            postgresql_using="gin",
            postgresql_ops={"deal_reference": "gin_trgm_ops"},
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    deal_reference: Mapped[str] = mapped_column(String(40), unique=True)
    counterparty_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("counterparties.id", ondelete="RESTRICT"), index=True)
    currency_code: Mapped[str] = mapped_column(CURRENCY_CODE, ForeignKey("currencies.code", ondelete="RESTRICT"))
    deal_type: Mapped[DealType] = mapped_column(str_enum(DealType, "deal_type"))
    direction: Mapped[DealDirection] = mapped_column(str_enum(DealDirection, "direction"))
    principal: Mapped[Decimal]
    #: Annual rate as a fraction (0.0525 = 5.25%); negative allowed.
    interest_rate: Mapped[Decimal] = mapped_column(INTEREST_RATE)
    day_count: Mapped[DayCount] = mapped_column(str_enum(DayCount, "day_count"))
    deal_date: Mapped[date]
    value_date: Mapped[date]
    maturity_date: Mapped[date] = mapped_column(index=True)
    interest_frequency: Mapped[InterestFrequency] = mapped_column(str_enum(InterestFrequency, "interest_frequency"))
    settlement_status: Mapped[DealStatus] = mapped_column(str_enum(DealStatus, "settlement_status"), server_default=text("'PENDING'"))
