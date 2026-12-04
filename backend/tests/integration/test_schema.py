"""The database enforces the §3.4 rules itself, whatever code writes to it."""

import uuid
from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from app.models import AppSettings, CashFlow, Counterparty, Currency, FundingSource, MoneyMarketDeal
from app.models.enums import (
    CashFlowCategory,
    CashFlowSource,
    CashFlowStatus,
    CounterpartyType,
    CreditRating,
    DayCount,
    DealDirection,
    DealType,
    FlowDirection,
    FundingType,
    InterestFrequency,
    RiskBand,
)

pytestmark = pytest.mark.integration


def add_counterparty(db: Session, name: str | None = None) -> Counterparty:
    cp = Counterparty(
        name=name or f"Test Bank {uuid.uuid4().hex[:6]}",
        counterparty_type=CounterpartyType.BANK,
        country_code="GB",
        credit_rating=CreditRating.A,
        risk_classification=RiskBand.LOW,
    )
    db.add(cp)
    db.flush()
    return cp


def new_deal(db: Session, **overrides: object) -> MoneyMarketDeal:
    fields: dict[str, object] = {
        "deal_reference": f"MMD-TEST-{uuid.uuid4().hex[:6]}",
        "counterparty_id": add_counterparty(db).id,
        "currency_code": "USD",
        "deal_type": DealType.TERM_DEPOSIT,
        "direction": DealDirection.LEND,
        "principal": Decimal("1250000.1234"),
        "interest_rate": Decimal("0.0525"),
        "day_count": DayCount.ACT_360,
        "deal_date": date(2026, 11, 10),
        "value_date": date(2026, 11, 12),
        "maturity_date": date(2027, 2, 12),
        "interest_frequency": InterestFrequency.AT_MATURITY,
    }
    return MoneyMarketDeal(**(fields | overrides))


# ---------- reference data and settings ----------


def test_reference_data_and_settings_are_loaded(db: Session) -> None:
    currencies = {c.code: c for c in db.scalars(select(Currency))}
    assert sorted(currencies) == ["AUD", "CHF", "EUR", "GBP", "JPY", "SGD", "USD"]
    assert currencies["JPY"].minor_units == 0
    assert currencies["GBP"].day_count is DayCount.ACT_365F

    settings = db.get_one(AppSettings, 1)
    assert settings.base_currency == "USD"
    assert settings.business_date.isoweekday() <= 5  # business dates are weekdays


def test_settings_stay_a_single_row(db: Session) -> None:
    with pytest.raises(IntegrityError, match="ck_app_settings_single_row"):
        db.execute(text("INSERT INTO app_settings (id, business_date, base_currency) VALUES (2, '2026-12-04', 'USD')"))


# ---------- ORM mapping ----------


def test_a_deal_round_trips_exactly(db: Session) -> None:
    deal = new_deal(db)
    db.add(deal)
    db.flush()
    db.expire_all()

    stored = db.get_one(MoneyMarketDeal, deal.id)
    assert stored.principal == Decimal("1250000.1234")  # exact NUMERIC, never float
    assert stored.interest_rate == Decimal("0.05250000")
    assert stored.deal_type is DealType.TERM_DEPOSIT
    assert stored.id.version == 7  # uuidv7(): time-ordered keys
    assert stored.version == 1
    assert isinstance(stored.created_at, datetime)
    assert stored.created_at.tzinfo is not None


def test_a_stale_update_is_refused(db: Session) -> None:
    """Optimistic locking (§4.1): someone else's save in between makes ours fail."""
    deal = new_deal(db)
    db.add(deal)
    db.flush()
    db.execute(text("UPDATE money_market_deals SET version = version + 1 WHERE id = :id"), {"id": deal.id})

    deal.interest_rate = Decimal("0.06")
    with pytest.raises(StaleDataError):
        db.flush()


# ---------- check constraints ----------


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"principal": Decimal("0")}, "ck_money_market_deals_principal_positive"),
        ({"value_date": date(2026, 11, 9)}, "ck_money_market_deals_value_after_deal_date"),
        ({"maturity_date": date(2026, 11, 12)}, "ck_money_market_deals_maturity_after_value_date"),
        ({"interest_rate": Decimal("1.5")}, "ck_money_market_deals_interest_rate_range"),
    ],
    ids=["zero principal", "value before deal date", "maturity on value date", "rate above 100%"],
)
def test_deal_rules(db: Session, overrides: dict[str, object], constraint: str) -> None:
    db.add(new_deal(db, **overrides))
    with pytest.raises(IntegrityError, match=constraint):
        db.flush()


def test_enum_columns_reject_unknown_values(db: Session) -> None:
    with pytest.raises(IntegrityError, match="ck_counterparties_counterparty_type"):
        db.execute(
            text(
                "INSERT INTO counterparties (name, counterparty_type, country_code, credit_rating, risk_classification) "
                "VALUES ('Broker Ltd', 'BROKER', 'GB', 'A', 'LOW')"
            )
        )


def test_a_settled_cash_flow_needs_its_actuals(db: Session) -> None:
    db.add(
        CashFlow(
            transaction_reference="CF-TEST-1",
            currency_code="EUR",
            direction=FlowDirection.IN,
            category=CashFlowCategory.CUSTOMER,
            source=CashFlowSource.MANUAL,
            amount=Decimal("1000"),
            expected_date=date(2026, 12, 1),
            status=CashFlowStatus.SETTLED,
        )
    )
    with pytest.raises(IntegrityError, match="ck_cash_flows_settled_has_actuals"):
        db.flush()


def test_utilization_cannot_exceed_the_limit(db: Session) -> None:
    db.add(
        FundingSource(
            name="Test committed line",
            funding_type=FundingType.COMMITTED_LINE,
            currency_code="USD",
            available_amount=Decimal("100"),
            utilized_amount=Decimal("100.01"),
        )
    )
    with pytest.raises(IntegrityError, match="ck_funding_sources_utilization_range"):
        db.flush()


# ---------- uniqueness and references ----------


def test_counterparty_names_are_unique_ignoring_case(db: Session) -> None:
    add_counterparty(db, "Northbridge Capital Bank")
    with pytest.raises(IntegrityError, match="uq_counterparties_name_lower"):
        add_counterparty(db, "NORTHBRIDGE capital bank")


def test_referenced_rows_cannot_be_deleted(db: Session) -> None:
    add_counterparty(db)  # domiciled in GB
    with pytest.raises(IntegrityError, match="fk_counterparties_country_code_countries"):
        db.execute(text("DELETE FROM countries WHERE code = 'GB'"))


# ---------- audit trail ----------


def _add_audit_entry(db: Session) -> int:
    entry_id: int = db.execute(
        text("INSERT INTO audit_logs (action, entity_type, summary) VALUES ('EXPORT', 'deal', 'Exported 3 rows') RETURNING id")
    ).scalar_one()
    return entry_id


@pytest.mark.parametrize(
    "statement",
    ["UPDATE audit_logs SET summary = 'rewritten' WHERE id = :id", "DELETE FROM audit_logs WHERE id = :id"],
    ids=["update", "delete"],
)
def test_the_audit_log_is_append_only(db: Session, statement: str) -> None:
    entry_id = _add_audit_entry(db)
    with pytest.raises(DBAPIError, match="audit_logs is append-only"):
        db.execute(text(statement), {"id": entry_id})


def test_orm_updates_to_audit_entries_are_refused_too(db: Session) -> None:
    from app.models import AuditLog

    entry_id = _add_audit_entry(db)
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(update(AuditLog).where(AuditLog.id == entry_id).values(summary="rewritten"))
