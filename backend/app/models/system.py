"""App settings, the audit trail and seeding bookkeeping (§3.3)."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Identity, Index, SmallInteger, String, Text, func, text
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import CURRENCY_CODE, Base, VersionedMixin, str_enum, uuid_pk
from app.models.enums import AuditAction


class AppSettings(VersionedMixin, Base):
    """The single settings row (id = 1). The engines read T0 from here, never the clock (A8, C4)."""

    __tablename__ = "app_settings"
    __table_args__ = (
        CheckConstraint("id = 1", name="single_row"),
        CheckConstraint("min_liquidity_buffer >= 0", name="min_liquidity_buffer_non_negative"),
    )

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, server_default=text("1"))
    business_date: Mapped[date]
    base_currency: Mapped[str] = mapped_column(CURRENCY_CODE, ForeignKey("currencies.code", ondelete="RESTRICT"))
    #: B_min (§5.8), in the base currency.
    min_liquidity_buffer: Mapped[Decimal] = mapped_column(server_default=text("0"))
    include_facilities_default: Mapped[bool] = mapped_column(server_default=text("false"))
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))


class AuditLog(Base):
    """Append-only (a trigger refuses UPDATE and DELETE). Written in the same transaction as the change (§1.4, C14)."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_occurred_at", text("occurred_at DESC")),
        Index(None, "entity_type", "entity_id"),
        Index(None, "actor_user_id", "occurred_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(server_default=func.now())
    #: Null when no one was signed in, e.g. a failed sign-in.
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    action: Mapped[AuditAction] = mapped_column(str_enum(AuditAction, "action"))
    entity_type: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[str | None] = mapped_column(String(64))
    #: One line describing the event, shown in the audit log screen.
    summary: Mapped[str] = mapped_column(Text)
    #: Field-level diff: {"field": [before, after]}.
    changes: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    request_id: Mapped[str | None] = mapped_column(String(64))
    ip_address: Mapped[str | None] = mapped_column(INET)


class SeedRun(Base):
    """One row per `lrs seed`: what produced the synthetic data (§6.1, C13)."""

    __tablename__ = "seed_runs"

    id: Mapped[uuid.UUID] = uuid_pk()
    seed: Mapped[int] = mapped_column(BigInteger)
    generator_version: Mapped[str] = mapped_column(String(40))
    reference_date: Mapped[date]
    config: Mapped[dict[str, Any]] = mapped_column(JSONB)
    row_counts: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class SyntheticLabel(Base):
    """Ground truth for anomaly evaluation. Read only by evaluation code, never by features (C6)."""

    __tablename__ = "synthetic_labels"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    seed_run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("seed_runs.id", ondelete="RESTRICT"), index=True)
    cash_flow_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("cash_flows.id", ondelete="RESTRICT"))
    currency_code: Mapped[str] = mapped_column(CURRENCY_CODE, ForeignKey("currencies.code", ondelete="RESTRICT"))
    label_date: Mapped[date]
    anomaly_type: Mapped[str] = mapped_column(String(40))
