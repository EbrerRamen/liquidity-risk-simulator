"""Cash-flow endpoints: views, manual flows, settle, fail, cancel, delete, actions (TECHNICAL_PLAN §5.4)."""

from datetime import date
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.models import AppSettings, CashAccount
from app.models.enums import AccountType, AuditAction
from tests.integration.conftest import As, counterparty_body, deal_body, last_audit, ok

pytestmark = pytest.mark.integration
URL = "/api/v1/cash-flows"


def manual(**kw: Any) -> dict[str, Any]:
    return {"direction": "IN", "category": "CUSTOMER", "currency_code": "USD", "amount": "250000.00", "expected_date": "2026-11-20", **kw}


def move_t0(db: Session, d: date) -> None:
    db.get_one(AppSettings, 1).business_date = d
    db.flush()


@pytest.fixture
def deal(analyst: As) -> dict[str, Any]:
    cp = ok(analyst.post("/api/v1/counterparties", json=counterparty_body()), 201)
    result: dict[str, Any] = ok(analyst.post("/api/v1/deals", json=deal_body(cp["id"])), 201)
    return result


def test_manual_flow_lifecycle(analyst: As, viewer: As, admin: As, db: Session) -> None:
    flow = ok(analyst.post(URL, json=manual()), 201)
    assert flow["source"] == "MANUAL"
    assert flow["transaction_reference"].startswith("CF-20261120-M")
    assert flow["actions"] == {"settle": True, "fail": True, "edit": True, "cancel": True, "delete": False}
    assert ok(viewer.get(f"{URL}/{flow['id']}"))["actions"] == {
        "settle": False,
        "fail": False,
        "edit": False,
        "cancel": False,
        "delete": False,
    }
    assert ok(admin.get(f"{URL}/{flow['id']}"))["actions"]["delete"] is True

    edited = ok(analyst.patch(f"{URL}/{flow['id']}", json={"amount": "300000.00", "version": 1}))
    assert (edited["amount"], edited["version"]) == ("300000.00", 2)
    assert last_audit(db).changes == {"amount": ["250000.0000", "300000.00"]}

    cancelled = ok(analyst.post(f"{URL}/{flow['id']}/cancel", json={"version": 2}))
    assert cancelled["status"] == "CANCELLED"
    assert analyst.patch(f"{URL}/{flow['id']}", json={"amount": "1.00", "version": cancelled["version"]}).status_code == 409
    assert admin.delete(f"{URL}/{flow['id']}", params={"version": cancelled["version"]}).status_code == 204


@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        ({"category": "PRINCIPAL"}, "category"),
        ({"expected_date": "2026-11-12"}, "expected_date"),
        ({"currency_code": "JPY", "amount": "10.5"}, "amount"),
    ],
    ids=["principal is scheduled only", "not after T0", "JPY decimals"],
)
def test_manual_flow_rules(analyst: As, overrides: dict[str, str], field: str) -> None:
    response = analyst.post(URL, json=manual(**overrides))
    assert response.status_code == 422
    assert [e["field"] for e in response.json()["errors"]] == [field]


def test_scheduled_flows_change_only_through_their_deal(analyst: As, admin: As, deal: dict[str, Any]) -> None:
    flow = ok(analyst.get(f"/api/v1/deals/{deal['id']}/cash-flows"))[0]
    assert analyst.patch(f"{URL}/{flow['id']}", json={"amount": "1.00", "version": 1}).json()["title"] == "Scheduled flow"
    assert analyst.post(f"{URL}/{flow['id']}/cancel", json={"version": 1}).status_code == 409
    assert admin.delete(f"{URL}/{flow['id']}", params={"version": 1}).status_code == 409


def test_views_follow_the_business_date(analyst: As, viewer: As, db: Session) -> None:
    ok(analyst.post(URL, json=manual(expected_date="2026-11-13")), 201)
    ok(analyst.post(URL, json=manual(expected_date="2026-11-20", direction="OUT")), 201)
    assert ok(viewer.get(URL))["total"] == 2  # upcoming by default
    move_t0(db, date(2026, 11, 16))
    overdue = ok(viewer.get(URL, params={"view": "overdue"}))
    assert overdue["total"] == 1
    assert overdue["items"][0]["overdue"] is True
    assert ok(viewer.get(URL))["total"] == 1
    summary = ok(viewer.get(f"{URL}/summary"))
    assert summary["upcoming"] == {"count": 1, "inflows": "0.00", "outflows": "250000.00"}
    assert summary["overdue"] == {"count": 1, "inflows": "250000.00", "outflows": "0.00"}


def test_settle_rules(analyst: As, db: Session) -> None:
    flow = ok(analyst.post(URL, json=manual(expected_date="2026-11-13")), 201)
    db.add(
        CashAccount(
            currency_code="USD", name="USD nostro", account_type=AccountType.NOSTRO, opening_balance=0, opening_date=date(2026, 11, 13)
        )
    )
    move_t0(db, date(2026, 11, 16))
    settle = f"{URL}/{flow['id']}/settle"

    def errors(body: dict[str, Any]) -> list[str]:
        return [e["field"] for e in analyst.post(settle, json={"version": 1, **body}).json()["errors"]]

    assert errors({"actual_date": "2026-11-17", "settled_amount": "250000.00"}) == ["actual_date"]  # after T0
    assert errors({"actual_date": "2026-11-13", "settled_amount": "250000.00"}) == ["actual_date"]  # on the account's opening date
    assert errors({"actual_date": "2026-11-16", "settled_amount": "249000.00"}) == ["note"]  # short paid, no reason

    done = ok(
        analyst.post(
            settle, json={"version": 1, "actual_date": "2026-11-16", "settled_amount": "249000.00", "note": "Bank charges deducted"}
        )
    )
    assert (done["status"], done["settled_amount"], done["note"]) == ("SETTLED", "249000.00", "Bank charges deducted")
    entry = last_audit(db)
    assert (entry.action, entry.summary) == (AuditAction.SETTLE, f"Settled {flow['transaction_reference']}: 249000.00 USD on 2026-11-16")
    again = analyst.post(settle, json={"version": done["version"], "actual_date": "2026-11-16", "settled_amount": "1.00"})
    assert again.json()["title"] == "Already closed"


def test_failing_the_value_date_principal_fails_the_deal(analyst: As, deal: dict[str, Any], db: Session) -> None:
    first = ok(analyst.get(f"/api/v1/deals/{deal['id']}/cash-flows"))[0]
    short = analyst.post(f"{URL}/{first['id']}/fail", json={"version": 1, "note": "no"})
    assert short.status_code == 422
    failed = ok(analyst.post(f"{URL}/{first['id']}/fail", json={"version": 1, "note": "Counterparty didn't pay"}))
    assert failed["status"] == "FAILED"
    assert last_audit(db).action is AuditAction.FAIL
    after = ok(analyst.get(f"/api/v1/deals/{deal['id']}"))
    assert after["settlement_status"] == "FAILED"
    assert after["flows"] == {"total": 3, "settled": 0, "projected": 0}


def test_settling_both_principals_matures_the_deal(analyst: As, deal: dict[str, Any], db: Session) -> None:
    out, back, _interest = ok(analyst.get(f"/api/v1/deals/{deal['id']}/cash-flows"))
    move_t0(db, date(2027, 2, 16))
    ok(analyst.post(f"{URL}/{out['id']}/settle", json={"version": 1, "actual_date": "2026-11-16", "settled_amount": "10000000.00"}))
    assert ok(analyst.get(f"/api/v1/deals/{deal['id']}"))["settlement_status"] == "SETTLED"
    ok(analyst.post(f"{URL}/{back['id']}/settle", json={"version": 1, "actual_date": "2027-02-16", "settled_amount": "10000000.00"}))
    assert ok(analyst.get(f"/api/v1/deals/{deal['id']}"))["settlement_status"] == "MATURED"


def test_list_filters_and_export(analyst: As, viewer: As, deal: dict[str, Any], db: Session) -> None:
    ok(analyst.post(URL, json=manual()), 201)
    assert ok(viewer.get(URL, params={"source": "MANUAL"}))["total"] == 1
    assert ok(viewer.get(URL, params={"deal_id": deal["id"]}))["total"] == 3
    assert ok(viewer.get(URL, params={"q": "MMD-2026-000001"}))["total"] == 3
    assert ok(viewer.get(URL, params={"category": "INTEREST"}))["items"][0]["amount"] == "134166.67"
    response = viewer.get(f"{URL}/export.csv", params={"view": "all"})
    assert response.headers["x-row-count"] == "4"
    assert last_audit(db).summary == "Exported 4 cash flows (CSV)"
