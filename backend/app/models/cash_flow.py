"""Projected and settled cash flows (§3.2, §5.4, A10)."""

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import CURRENCY_CODE, AuditedMixin, Base, SyntheticMixin, str_enum, uuid_pk
from app.models.enums import CashFlowCategory, CashFlowSource, CashFlowStatus, FlowDirection


class CashFlow(AuditedMixin, SyntheticMixin, Base):
    __tablename__ = "cash_flows"
    __table_args__ = (
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("settled_amount >= 0", name="settled_amount_non_negative"),
        CheckConstraint("status <> 'SETTLED' OR (actual_date IS NOT NULL AND settled_amount IS NOT NULL)", name="settled_has_actuals"),
        # Projections read projected flows by date; history reads settled flows by actual date (§3.4, C11).
        Index("ix_cash_flows_projected", "currency_code", "expected_date", postgresql_where=text("status = 'PROJECTED'")),
        Index("ix_cash_flows_settled", "currency_code", "actual_date", postgresql_where=text("status = 'SETTLED'")),
        Index(None, "counterparty_id", "expected_date"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    transaction_reference: Mapped[str] = mapped_column(String(40), unique=True)
    deal_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("money_market_deals.id", ondelete="RESTRICT"), index=True)
    counterparty_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("counterparties.id", ondelete="RESTRICT"))
    currency_code: Mapped[str] = mapped_column(CURRENCY_CODE, ForeignKey("currencies.code", ondelete="RESTRICT"))
    direction: Mapped[FlowDirection] = mapped_column(str_enum(FlowDirection, "direction"))
    category: Mapped[CashFlowCategory] = mapped_column(str_enum(CashFlowCategory, "category"))
    source: Mapped[CashFlowSource] = mapped_column(str_enum(CashFlowSource, "source"))
    #: Expected amount, positive; `direction` gives the sign (§5.2).
    amount: Mapped[Decimal]
    expected_date: Mapped[date]
    settled_amount: Mapped[Decimal | None]
    actual_date: Mapped[date | None]
    status: Mapped[CashFlowStatus] = mapped_column(str_enum(CashFlowStatus, "status"), server_default=text("'PROJECTED'"))
    #: Free text recorded on settlement or failure.
    note: Mapped[str | None] = mapped_column(Text)
