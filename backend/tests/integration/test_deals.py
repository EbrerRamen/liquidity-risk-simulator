"""Deal endpoints: booking with a schedule, amendment, locking, cancel, delete, preview (TECHNICAL_PLAN §5.3, C10)."""

from datetime import date
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.models import AppSettings
from app.models.enums import AuditAction
from tests.integration.conftest import As, counterparty_body, deal_body, last_audit, ok

pytestmark = pytest.mark.integration
URL = "/api/v1/deals"


@pytest.fixture
def cp(analyst: As) -> dict[str, Any]:
    result: dict[str, Any] = ok(analyst.post("/api/v1/counterparties", json=counterparty_body()), 201)
    return result


def flows(user: As, deal_id: str) -> list[tuple[str, str, str, str, str]]:
    return [
        (f["category"], f["direction"], f["amount"], f["expected_date"], f["status"]) for f in ok(user.get(f"{URL}/{deal_id}/cash-flows"))
    ]


def test_preview_matches_the_golden_schedule(analyst: As, cp: dict[str, Any]) -> None:
    preview = ok(analyst.post(f"{URL}/preview-schedule", json=deal_body(cp["id"])))
    assert (preview["tenor_days"], preview["net_interest"], preview["periods"]) == (92, "134166.67", 1)
    assert [(f["kind"], f["direction"], f["amount"]) for f in preview["flows"]] == [
        ("PRINCIPAL", "OUT", "10000000.00"),
        ("INTEREST", "IN", "134166.67"),
        ("PRINCIPAL", "IN", "10000000.00"),
    ]


def test_booking_generates_the_schedule(analyst: As, viewer: As, cp: dict[str, Any], db: Session) -> None:
    deal = ok(analyst.post(URL, json=deal_body(cp["id"])), 201)
    assert deal["deal_reference"] == "MMD-2026-000001"
    assert deal["settlement_status"] == "PENDING"
    assert deal["locked"] is False
    assert deal["net_interest"] == "134166.67"
    assert deal["principal_base"] == "10000000.00"
    assert deal["flows"] == {"total": 3, "settled": 0, "projected": 3}
    assert deal["counterparty_name"] == "Northbridge Capital Bank"
    assert flows(viewer, deal["id"]) == [
        ("PRINCIPAL", "OUT", "10000000.00", "2026-11-16", "PROJECTED"),
        ("PRINCIPAL", "IN", "10000000.00", "2027-02-16", "PROJECTED"),
        ("INTEREST", "IN", "134166.67", "2027-02-16", "PROJECTED"),
    ]
    assert last_audit(db).summary == "Booked MMD-2026-000001 (LEND 10000000.00 USD)"
    second = ok(analyst.post(URL, json=deal_body(cp["id"])), 201)
    assert second["deal_reference"] == "MMD-2026-000002"


@pytest.mark.parametrize(
    ("overrides", "field", "message"),
    [
        ({"value_date": "2026-11-12"}, "value_date", "must be after the business date; 12 Nov 2026 is closed"),
        ({"value_date": "2026-11-14"}, "value_date", "14 Nov 2026 is a Saturday; the next business day is 16 Nov 2026"),
        ({"maturity_date": "2026-11-16"}, "maturity_date", "must be after the value date"),
        ({"deal_date": "2026-11-13"}, "deal_date", "can't be after the business date (12 Nov 2026)"),
        ({"deal_type": "OVERNIGHT", "maturity_date": "2026-11-18"}, "maturity_date", "overnight deals mature on the next business day"),
        ({"currency_code": "JPY", "principal": "1000.50"}, "principal", "use at most 0 decimal places for JPY"),
        ({"currency_code": "XXX"}, "currency_code", "choose a currency"),
    ],
    ids=[
        "value date not after T0",
        "weekend value date",
        "maturity on value date",
        "trade date after T0",
        "overnight tenor",
        "JPY decimals",
        "unknown currency",
    ],
)
def test_booking_rules(analyst: As, cp: dict[str, Any], overrides: dict[str, str], field: str, message: str) -> None:
    response = analyst.post(URL, json=deal_body(cp["id"], **overrides))
    assert response.status_code == 422, response.text
    assert {"field": field, "message": message} in response.json()["errors"]


def test_an_inactive_counterparty_cannot_book(analyst: As, cp: dict[str, Any]) -> None:
    ok(analyst.patch(f"/api/v1/counterparties/{cp['id']}", json={"is_active": False, "version": 1}))
    response = analyst.post(URL, json=deal_body(cp["id"]))
    assert response.json()["errors"] == [
        {"field": "counterparty_id", "message": "Northbridge Capital Bank is inactive and can't be used for new deals"}
    ]


def test_amending_regenerates_the_schedule(analyst: As, cp: dict[str, Any], db: Session) -> None:
    deal = ok(analyst.post(URL, json=deal_body(cp["id"])), 201)
    amended = ok(analyst.patch(f"{URL}/{deal['id']}", json={"interest_rate": "0.06", "version": 1}))
    assert amended["version"] == 2
    assert amended["net_interest"] == "153333.33"  # 10m x 6% x 92 / 360
    assert amended["flows"] == {"total": 3, "settled": 0, "projected": 3}
    entry = last_audit(db)
    assert (entry.action, entry.summary) == (AuditAction.UPDATE, "Amended MMD-2026-000001; schedule regenerated")
    assert entry.changes == {"interest_rate": ["0.05250000", "0.06"]}


def test_settling_the_principal_locks_the_terms(analyst: As, admin: As, cp: dict[str, Any], db: Session) -> None:
    deal = ok(analyst.post(URL, json=deal_body(cp["id"])), 201)
    first = ok(analyst.get(f"{URL}/{deal['id']}/cash-flows"))[0]
    # Move T0 past the value date and settle the principal out.
    db.get_one(AppSettings, 1).business_date = date(2026, 11, 16)
    db.flush()
    ok(
        analyst.post(
            f"/api/v1/cash-flows/{first['id']}/settle", json={"version": 1, "actual_date": "2026-11-16", "settled_amount": "10000000.00"}
        )
    )

    settled = ok(analyst.get(f"{URL}/{deal['id']}"))
    assert (settled["settlement_status"], settled["locked"]) == ("SETTLED", True)
    locked = analyst.patch(f"{URL}/{deal['id']}", json={"interest_rate": "0.06", "version": settled["version"]})
    assert locked.status_code == 409
    assert locked.json()["title"] == "Economics are locked"
    assert admin.delete(f"{URL}/{deal['id']}", params={"version": settled["version"]}).status_code == 409


def test_cancel(analyst: As, viewer: As, cp: dict[str, Any], db: Session) -> None:
    deal = ok(analyst.post(URL, json=deal_body(cp["id"])), 201)
    cancelled = ok(analyst.post(f"{URL}/{deal['id']}/cancel", json={"version": 1}))
    assert cancelled["settlement_status"] == "CANCELLED"
    assert {f[4] for f in flows(viewer, deal["id"])} == {"CANCELLED"}
    assert last_audit(db).summary == "Cancelled MMD-2026-000001; 3 projected flows cancelled"
    again = analyst.post(f"{URL}/{deal['id']}/cancel", json={"version": cancelled["version"]})
    assert again.status_code == 409
    # A cancelled deal is out of the live list but in the closed one.
    assert ok(viewer.get(URL))["total"] == 0
    assert ok(viewer.get(URL, params={"scope": "closed"}))["total"] == 1


def test_delete_removes_an_unsettled_deal_and_its_flows(analyst: As, admin: As, viewer: As, cp: dict[str, Any]) -> None:
    deal = ok(analyst.post(URL, json=deal_body(cp["id"])), 201)
    assert admin.delete(f"{URL}/{deal['id']}", params={"version": 1}).status_code == 204
    assert viewer.get(f"{URL}/{deal['id']}").status_code == 404
    assert ok(viewer.get("/api/v1/cash-flows", params={"view": "all"}))["total"] == 0


def test_list_sort_filter_and_summary(analyst: As, viewer: As, cp: dict[str, Any], eur_rate: None) -> None:
    ok(analyst.post(URL, json=deal_body(cp["id"], principal="5000000.00")), 201)  # 5m USD
    ok(
        analyst.post(
            URL, json=deal_body(cp["id"], currency_code="EUR", principal="6000000.00", direction="BORROW", maturity_date="2026-12-02")
        ),
        201,
    )  # 6.48m USD
    ok(analyst.post(URL, json=deal_body(cp["id"], principal="7000000.00")), 201)  # 7m USD

    by_principal = ok(viewer.get(URL, params={"sort": "-principal"}))["items"]
    assert [d["principal"] for d in by_principal] == ["7000000.00", "6000000.00", "5000000.00"]  # sorted in the base currency
    assert ok(viewer.get(URL, params={"currency_code": "EUR"}))["total"] == 1
    assert ok(viewer.get(URL, params={"q": "northbridge"}))["total"] == 3
    assert ok(viewer.get(URL, params={"maturity_to": "2026-12-31"}))["total"] == 1

    summary = ok(viewer.get(f"{URL}/summary"))
    assert summary == {
        "base_currency": "USD",
        "live": 3,
        "borrowed": "6480000.00",
        "lent": "12000000.00",
        "maturing_30d": 1,
        "next_maturity": {"deal_id": summary["next_maturity"]["deal_id"], "reference": "MMD-2026-000002", "date": "2026-12-02"},
    }


def test_export(analyst: As, viewer: As, cp: dict[str, Any], db: Session) -> None:
    ok(analyst.post(URL, json=deal_body(cp["id"])), 201)
    response = viewer.get(f"{URL}/export.csv")
    assert response.headers["x-row-count"] == "1"
    assert "MMD-2026-000001,Northbridge Capital Bank,USD,TERM_DEPOSIT,LEND" in response.text
    assert last_audit(db).action is AuditAction.EXPORT
