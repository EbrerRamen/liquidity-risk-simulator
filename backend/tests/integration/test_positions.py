"""Funding sources, liquid assets, cash accounts and currency exposures (TECHNICAL_PLAN §4.3, A1-A3, §5.5)."""

from datetime import date
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.models import CashFlow
from app.models.enums import CashFlowCategory, CashFlowSource, CashFlowStatus, FlowDirection
from tests.integration.conftest import As, counterparty_body, ok

pytestmark = pytest.mark.integration


@pytest.fixture
def cp(analyst: As) -> dict[str, Any]:
    result: dict[str, Any] = ok(analyst.post("/api/v1/counterparties", json=counterparty_body()), 201)
    return result


def errors(response: Any) -> list[str]:
    assert response.status_code in (409, 422), response.text
    return [e["field"] for e in response.json().get("errors", [])]


# ---------- funding sources ----------

FUNDING = "/api/v1/funding-sources"


def line(cp_id: str | None, **kw: Any) -> dict[str, Any]:
    return {
        "name": "Kestrel committed line",
        "funding_type": "COMMITTED_LINE",
        "currency_code": "EUR",
        "counterparty_id": cp_id,
        "available_amount": "150000000.00",
        "utilized_amount": "50000000.00",
        **kw,
    }


def test_a_deposit_pool_has_one_balance_and_no_provider(analyst: As, cp: dict[str, Any]) -> None:
    pool = ok(
        analyst.post(FUNDING, json=line(cp["id"], name="Retail deposits EUR", funding_type="RETAIL_DEPOSITS", utilized_amount="1.00")), 201
    )
    assert (pool["counterparty_id"], pool["utilized_amount"], pool["available_amount"]) == (None, "150000000.00", "150000000.00")
    assert (pool["headroom"], pool["utilization"], pool["liquidity_treatment"]) == (None, None, "FUNDING")


def test_a_line_has_headroom(analyst: As, viewer: As, cp: dict[str, Any], eur_rate: None) -> None:
    row = ok(analyst.post(FUNDING, json=line(cp["id"])), 201)
    assert (row["headroom"], row["utilization"], row["liquidity_treatment"]) == ("100000000.00", "0.3333", "HEADROOM_IF_INCLUDED")
    assert row["counterparty_name"] == "Northbridge Capital Bank"
    ok(
        analyst.post(FUNDING, json=line(None, name="Retail deposits EUR", funding_type="RETAIL_DEPOSITS", available_amount="200000000.00")),
        201,
    )
    summary = ok(viewer.get(f"{FUNDING}/summary"))
    # Deposits 200m, drawn 50m, committed headroom 100m; EUR at 1.08.
    assert summary == {
        "base_currency": "USD",
        "total_funding": "270000000.00",
        "deposits": "216000000.00",
        "drawn_lines": "54000000.00",
        "deposit_share": "0.8000",
        "committed_headroom": "108000000.00",
        "memo_capacity": "0.00",
        "sources": 2,
    }


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"utilized_amount": "150000000.01"}, "utilized_amount"),
        ({"counterparty_id": None}, "counterparty_id"),
        ({"maturity_date": "2026-11-12"}, "maturity_date"),
    ],
    ids=["drawn over the limit", "a line needs a provider", "maturity not after T0"],
)
def test_funding_rules(analyst: As, cp: dict[str, Any], body: dict[str, Any], field: str) -> None:
    assert errors(analyst.post(FUNDING, json=line(cp["id"], **body))) == [field]


def test_funding_names_are_unique(analyst: As, cp: dict[str, Any]) -> None:
    ok(analyst.post(FUNDING, json=line(cp["id"])), 201)
    assert errors(analyst.post(FUNDING, json=line(cp["id"], name="KESTREL committed line"))) == ["name"]


def test_switching_a_line_to_a_deposit_pool_normalises_it(analyst: As, cp: dict[str, Any]) -> None:
    row = ok(analyst.post(FUNDING, json=line(cp["id"])), 201)
    pool = ok(analyst.patch(f"{FUNDING}/{row['id']}", json={"funding_type": "CORPORATE_DEPOSITS", "version": 1}))
    assert (pool["counterparty_id"], pool["utilized_amount"], pool["version"]) == (None, "150000000.00", 2)


# ---------- liquid assets ----------

ASSETS = "/api/v1/liquid-assets"


def security(**kw: Any) -> dict[str, Any]:
    return {
        "security_id": "us912828zq67",
        "name": "US Treasury 4.25% 2030",
        "asset_class": "GOVT_BOND",
        "currency_code": "USD",
        "market_value": "10000000.00",
        "haircut": "0.02",
        "maturity_date": "2030-01-15",
        **kw,
    }


def test_liquidity_value_and_summary(analyst: As, viewer: As) -> None:
    row = ok(analyst.post(ASSETS, json=security()), 201)
    assert (row["security_id"], row["liquidity_value"]) == ("US912828ZQ67", "9800000.00")
    ok(analyst.post(ASSETS, json=security(security_id="DE0001102580", haircut="0.05", is_encumbered=True)), 201)
    items = ok(viewer.get(ASSETS))["items"]
    assert [i["liquidity_value"] for i in items] == ["9800000.00", "0.00"]  # encumbered counts for nothing
    assert ok(viewer.get(ASSETS, params={"encumbrance": "encumbered"}))["total"] == 1
    summary = ok(viewer.get(f"{ASSETS}/summary"))
    assert (
        summary["liquidity_value"],
        summary["market_value_unencumbered"],
        summary["market_value_encumbered"],
        summary["weighted_haircut"],
    ) == (
        "9800000.00",
        "10000000.00",
        "10000000.00",
        "0.0200",
    )


def test_liquid_asset_rules(analyst: As) -> None:
    ok(analyst.post(ASSETS, json=security()), 201)
    assert errors(analyst.post(ASSETS, json=security())) == ["security_id"]  # already in the buffer
    assert analyst.post(ASSETS, json=security(security_id="NOT-AN-ISIN")).status_code == 422
    assert analyst.post(ASSETS, json=security(security_id="US0000000001", haircut="1")).status_code == 422


def test_the_security_id_is_fixed(analyst: As) -> None:
    row = ok(analyst.post(ASSETS, json=security()), 201)
    assert analyst.patch(f"{ASSETS}/{row['id']}", json={"security_id": "DE0001102580", "version": 1}).status_code == 422


# ---------- cash accounts ----------

ACCOUNTS = "/api/v1/cash-accounts"


def account(**kw: Any) -> dict[str, Any]:
    return {
        "currency_code": "USD",
        "name": "USD central bank reserve",
        "account_type": "CENTRAL_BANK_RESERVE",
        "opening_balance": "350000000.00",
        "opening_date": "2026-11-10",
        **kw,
    }


def settled(db: Session, direction: FlowDirection, amount: str, on: date) -> None:
    db.add(
        CashFlow(
            transaction_reference=f"CF-TEST-{direction.value}-{amount}",
            currency_code="USD",
            direction=direction,
            category=CashFlowCategory.CUSTOMER,
            source=CashFlowSource.MANUAL,
            amount=amount,
            expected_date=on,
            settled_amount=amount,
            actual_date=on,
            status=CashFlowStatus.SETTLED,
        )
    )
    db.flush()


def test_current_balance_rolls_forward_from_the_opening_balance(analyst: As, viewer: As, db: Session) -> None:
    row = ok(analyst.post(ACCOUNTS, json=account()), 201)
    settled(db, FlowDirection.IN, "5000000.00", date(2026, 11, 11))
    settled(db, FlowDirection.OUT, "2000000.00", date(2026, 11, 12))
    settled(db, FlowDirection.IN, "9.00", date(2026, 11, 10))  # on the opening date: already in the balance
    item = ok(viewer.get(ACCOUNTS))["items"][0]
    assert (item["current_balance"], item["movement"], item["settled_flows"], item["current_balance_base"]) == (
        "353000000.00",
        "3000000.00",
        2,
        "353000000.00",
    )
    assert ok(viewer.get(f"{ACCOUNTS}/{row['id']}"))["current_balance"] == "353000000.00"


def test_one_account_per_currency(analyst: As) -> None:
    ok(analyst.post(ACCOUNTS, json=account()), 201)
    assert errors(analyst.post(ACCOUNTS, json=account(name="Second USD"))) == ["currency_code"]
    assert errors(analyst.post(ACCOUNTS, json=account(currency_code="EUR", opening_date="2026-11-13"))) == ["opening_date"]


def test_an_anchored_account_cannot_be_deleted(analyst: As, admin: As, db: Session) -> None:
    row = ok(analyst.post(ACCOUNTS, json=account()), 201)
    settled(db, FlowDirection.IN, "1.00", date(2026, 11, 11))
    refused = admin.delete(f"{ACCOUNTS}/{row['id']}", params={"version": 1})
    assert refused.status_code == 409
    assert refused.json()["detail"].startswith("1 settled USD cash flows are anchored")
    assert analyst.patch(f"{ACCOUNTS}/{row['id']}", json={"currency_code": "EUR", "version": 1}).status_code == 422  # fixed


# ---------- currency exposures ----------

EXPOSURES = "/api/v1/currency-exposures"


def exposure(**kw: Any) -> dict[str, Any]:
    return {
        "currency_code": "EUR",
        "exposure_type": "FX_FORWARD",
        "position": "SHORT",
        "exposure_amount": "45000000.00",
        "value_date": "2026-12-14",
        "description": "Sell EUR forward",
        **kw,
    }


def test_rate_and_base_equivalent_are_computed_at_read_time(analyst: As, viewer: As, eur_rate: None) -> None:
    ok(analyst.post(EXPOSURES, json=exposure()), 201)
    ok(analyst.post(EXPOSURES, json=exposure(position="LONG", exposure_amount="5000000.00", exposure_type="OTHER", value_date=None)), 201)
    items = ok(viewer.get(EXPOSURES, params={"sort": "base_equivalent"}))["items"]
    assert [(i["rate"], i["base_equivalent"]) for i in items] == [("1.08000000", "-48600000.00"), ("1.08000000", "5400000.00")]
    summary = ok(viewer.get(f"{EXPOSURES}/summary"))
    assert summary["items"] == [
        {"currency_code": "EUR", "long": "5000000.00", "short": "45000000.00", "net": "-40000000.00", "net_base": "-43200000.00"}
    ]
    assert (summary["gross_base"], summary["net_base"]) == ("54000000.00", "-43200000.00")


def test_without_a_rate_there_is_no_base_equivalent(analyst: As) -> None:
    row = ok(analyst.post(EXPOSURES, json=exposure(currency_code="GBP")), 201)
    assert (row["rate"], row["base_equivalent"]) == (None, None)


@pytest.mark.parametrize(
    ("body", "field"),
    [({"currency_code": "USD"}, "currency_code"), ({"value_date": None}, "value_date"), ({"value_date": "2026-11-12"}, "value_date")],
    ids=["base currency", "forward without a value date", "value date not after T0"],
)
def test_exposure_rules(analyst: As, body: dict[str, Any], field: str) -> None:
    assert errors(analyst.post(EXPOSURES, json=exposure(**body))) == [field]
