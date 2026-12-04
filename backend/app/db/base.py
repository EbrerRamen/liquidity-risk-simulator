"""Declarative base and column conventions (TECHNICAL_PLAN §3.1)."""

import enum
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, ClassVar

from sqlalchemy import CHAR, DateTime, Enum, ForeignKey, MetaData, Numeric, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, declared_attr, mapped_column

#: Stable constraint names, so migrations can refer to them (and Alembic can drop them).
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

# Column types (§3.1). Money and rates are exact decimals, never floats.
MONEY = Numeric(20, 4)
FX_RATE = Numeric(18, 8)
INTEREST_RATE = Numeric(12, 8)
RATIO = Numeric(7, 6)
CURRENCY_CODE = CHAR(3)
COUNTRY_CODE = CHAR(2)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map: ClassVar[dict[Any, Any]] = {
        datetime: DateTime(timezone=True),
        Decimal: MONEY,
    }


def str_enum(enum_cls: type[enum.StrEnum], name: str) -> Enum:
    """VARCHAR + CHECK rather than a native PostgreSQL enum, which is painful to alter (D5)."""
    return Enum(
        enum_cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=max(len(m.value) for m in enum_cls),
        values_callable=lambda e: [m.value for m in e],
        validate_strings=True,
    )


def uuid_pk() -> Mapped[uuid.UUID]:
    # uuidv7() (PostgreSQL 18) is time-ordered, so new rows land at the end of the index.
    return mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("uuidv7()"))


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class AuthorMixin:
    """Who created and last changed the row. Null for rows written by the seeder."""

    @declared_attr
    def created_by(cls) -> Mapped[uuid.UUID | None]:
        return mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))

    @declared_attr
    def updated_by(cls) -> Mapped[uuid.UUID | None]:
        return mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))


class VersionedMixin:
    """Optimistic locking: an UPDATE whose version no longer matches fails with StaleDataError (§4.1)."""

    version: Mapped[int] = mapped_column(server_default=text("1"))

    @declared_attr.directive
    def __mapper_args__(cls) -> dict[str, Any]:
        return {"version_id_col": cls.__table__.c.version}  # type: ignore[attr-defined]


class AuditedMixin(TimestampMixin, AuthorMixin, VersionedMixin):
    """Every mutable table: timestamps, authors and a version (§3.1)."""


class SyntheticMixin:
    is_synthetic: Mapped[bool] = mapped_column(server_default=text("false"))
