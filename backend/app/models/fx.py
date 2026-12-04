"""FX rate history (§3.2, C5): base-currency units per 1 unit, looked up as "latest on or before"."""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Identity, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import CURRENCY_CODE, FX_RATE, Base, str_enum
from app.models.enums import FxRateSource


class FxRate(Base):
    __tablename__ = "fx_rates"
    __table_args__ = (
        # Also serves the as-of lookup: latest rate_date <= T0 per currency.
        UniqueConstraint("currency_code", "rate_date"),
        CheckConstraint("rate_to_base > 0", name="rate_positive"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    currency_code: Mapped[str] = mapped_column(CURRENCY_CODE, ForeignKey("currencies.code", ondelete="RESTRICT"))
    rate_date: Mapped[date]
    rate_to_base: Mapped[Decimal] = mapped_column(FX_RATE)
    source: Mapped[FxRateSource] = mapped_column(str_enum(FxRateSource, "source"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
