"""Reference data: ISO currencies and countries (§3.2). Loaded by the initial migration."""

from sqlalchemy import CheckConstraint, SmallInteger, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import COUNTRY_CODE, CURRENCY_CODE, Base, str_enum
from app.models.enums import DayCount


class Currency(Base):
    __tablename__ = "currencies"
    __table_args__ = (CheckConstraint("minor_units IN (0, 2, 3)", name="minor_units"),)

    code: Mapped[str] = mapped_column(CURRENCY_CODE, primary_key=True)  # ISO 4217
    name: Mapped[str] = mapped_column(String(60))
    minor_units: Mapped[int] = mapped_column(SmallInteger)
    #: Market convention for new deals in this currency.
    day_count: Mapped[DayCount] = mapped_column(str_enum(DayCount, "day_count"))


class Country(Base):
    __tablename__ = "countries"
    __table_args__ = (CheckConstraint("risk_tier BETWEEN 1 AND 5", name="risk_tier"),)

    code: Mapped[str] = mapped_column(COUNTRY_CODE, primary_key=True)  # ISO 3166-1 alpha-2
    name: Mapped[str] = mapped_column(String(100))
    #: Synthetic country risk, 1 (lowest) to 5.
    risk_tier: Mapped[int] = mapped_column(SmallInteger)
