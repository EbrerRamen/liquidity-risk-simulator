"""Counterparties and their point-in-time rating history (§3.2, A5, A14)."""

import uuid
from datetime import date, datetime

from sqlalchemy import BigInteger, ForeignKey, Identity, Index, String, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import COUNTRY_CODE, AuditedMixin, Base, SyntheticMixin, str_enum, uuid_pk
from app.models.enums import CounterpartyType, CreditRating, RiskBand


class Counterparty(AuditedMixin, SyntheticMixin, Base):
    __tablename__ = "counterparties"
    __table_args__ = (
        Index("uq_counterparties_name_lower", func.lower(text("name")), unique=True),
        # Fuzzy name search (pg_trgm).
        Index("ix_counterparties_name_trgm", "name", postgresql_using="gin", postgresql_ops={"name": "gin_trgm_ops"}),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(200))
    counterparty_type: Mapped[CounterpartyType] = mapped_column(str_enum(CounterpartyType, "counterparty_type"), index=True)
    country_code: Mapped[str] = mapped_column(COUNTRY_CODE, ForeignKey("countries.code", ondelete="RESTRICT"), index=True)
    #: Current rating; history in counterparty_rating_history.
    credit_rating: Mapped[CreditRating] = mapped_column(str_enum(CreditRating, "credit_rating"))
    #: Analyst-assigned. The model's score lives in risk_assessments (A5).
    risk_classification: Mapped[RiskBand] = mapped_column(str_enum(RiskBand, "risk_classification"))
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))


class CounterpartyRatingHistory(Base):
    """The rating as it was on each date, so ML features never see later ratings (A14)."""

    __tablename__ = "counterparty_rating_history"
    __table_args__ = (UniqueConstraint("counterparty_id", "effective_date"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    counterparty_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("counterparties.id", ondelete="RESTRICT"))
    credit_rating: Mapped[CreditRating] = mapped_column(str_enum(CreditRating, "credit_rating"))
    effective_date: Mapped[date]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
