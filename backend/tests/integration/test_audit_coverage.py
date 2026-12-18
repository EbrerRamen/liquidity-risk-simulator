"""Every mutation is audited (M2.4 exit criterion, TECHNICAL_PLAN C14).

One scenario performs every write the API offers, plus every CSV export
(exports are audited too, §4.2), and checks each adds exactly one audit entry
with the right action, actor and request ID. A route in the RBAC table that
writes but is missing from the scenario fails the coverage check, so new
endpoints must join the scenario.
"""

from datetime import date
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AppSettings, AuditLog
from app.models.enums import AuditAction
from tests.integration.conftest import As, counterparty_body, deal_body, ok
from tests.integration.test_rbac import EXPECTED

pytestmark = pytest.mark.integration

#: Writes that are deliberately not audited here, with the reason.
NOT_IN_SCENARIO = {
    ("POST", "/api/v1/auth/login"): "audited as LOGIN / LOGIN_FAILED; covered by test_auth.py",
    ("POST", "/api/v1/auth/refresh"): "token rotation, not a change to data",
    ("POST", "/api/v1/auth/logout"): "ends a session, not a change to data",
    ("PATCH", "/api/v1/system/settings"): "audited; covered by test_system.py",
    ("POST", "/api/v1/deals/preview-schedule"): "computes a schedule, saves nothing",
}


def _audited_routes() -> set[tuple[str, str]]:
    writes = {key for key in EXPECTED if key[0] != "GET"}
    exports = {key for key in EXPECTED if key[1].endswith("/export.csv")}
    return (writes | exports) - set(NOT_IN_SCENARIO)


def _count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(AuditLog)) or 0


def test_every_mutation_is_audited(analyst: As, admin: As, viewer: As, db: Session) -> None:
    covered: set[tuple[str, str]] = set()

    def step(user: As, method: str, template: str, url: str, action: AuditAction, status: int = 200, **kw: Any) -> Any:
        before = _count(db)
        response = getattr(user, method.lower())(url, **kw)
        assert response.status_code == status, f"{method} {url}: {response.text}"
        entries = db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(1)).all()
        assert _count(db) == before + 1, f"{method} {template} wrote {_count(db) - before} audit entries"
        assert entries[0].action is action, f"{method} {template}"
        assert entries[0].actor_user_id == user.user.id
        assert entries[0].request_id == response.headers["x-request-id"]
        covered.add((method, template))
        return response.json() if response.content and response.headers["content-type"].startswith("application/json") else None

    cps = "/api/v1/counterparties"
    cp = step(analyst, "POST", cps, cps, AuditAction.CREATE, 201, json=counterparty_body())
    step(analyst, "PATCH", f"{cps}/{{id}}", f"{cps}/{cp['id']}", AuditAction.UPDATE, json={"risk_classification": "MEDIUM", "version": 1})
    step(viewer, "GET", f"{cps}/export.csv", f"{cps}/export.csv", AuditAction.EXPORT)
    spare = ok(analyst.post(cps, json=counterparty_body(name="Spare Bank")), 201)
    step(admin, "DELETE", f"{cps}/{{id}}", f"{cps}/{spare['id']}", AuditAction.DELETE, 204, params={"version": 1})

    deals = "/api/v1/deals"
    deal = step(analyst, "POST", deals, deals, AuditAction.CREATE, 201, json=deal_body(cp["id"]))
    deal = step(
        analyst, "PATCH", f"{deals}/{{id}}", f"{deals}/{deal['id']}", AuditAction.UPDATE, json={"interest_rate": "0.06", "version": 1}
    )
    step(viewer, "GET", f"{deals}/export.csv", f"{deals}/export.csv", AuditAction.EXPORT)
    other = ok(analyst.post(deals, json=deal_body(cp["id"])), 201)
    step(analyst, "POST", f"{deals}/{{id}}/cancel", f"{deals}/{other['id']}/cancel", AuditAction.CANCEL, json={"version": 1})
    third = ok(analyst.post(deals, json=deal_body(cp["id"])), 201)
    step(admin, "DELETE", f"{deals}/{{id}}", f"{deals}/{third['id']}", AuditAction.DELETE, 204, params={"version": 1})

    flows = "/api/v1/cash-flows"
    body = {"direction": "IN", "category": "FEE", "currency_code": "USD", "amount": "100.00", "expected_date": "2026-11-13"}
    flow = step(analyst, "POST", flows, flows, AuditAction.CREATE, 201, json=body)
    flow = step(analyst, "PATCH", f"{flows}/{{id}}", f"{flows}/{flow['id']}", AuditAction.UPDATE, json={"amount": "120.00", "version": 1})
    step(viewer, "GET", f"{flows}/export.csv", f"{flows}/export.csv", AuditAction.EXPORT)
    db.get_one(AppSettings, 1).business_date = date(2026, 11, 16)
    db.flush()
    step(
        analyst,
        "POST",
        f"{flows}/{{id}}/settle",
        f"{flows}/{flow['id']}/settle",
        AuditAction.SETTLE,
        json={"version": flow["version"], "actual_date": "2026-11-16", "settled_amount": "120.00"},
    )
    body["expected_date"] = "2026-11-20"
    to_fail = ok(analyst.post(flows, json=body), 201)
    step(
        analyst,
        "POST",
        f"{flows}/{{id}}/fail",
        f"{flows}/{to_fail['id']}/fail",
        AuditAction.FAIL,
        json={"version": 1, "note": "Payer went silent"},
    )
    to_cancel = ok(analyst.post(flows, json=body), 201)
    step(analyst, "POST", f"{flows}/{{id}}/cancel", f"{flows}/{to_cancel['id']}/cancel", AuditAction.CANCEL, json={"version": 1})
    to_delete = ok(analyst.post(flows, json=body), 201)
    step(admin, "DELETE", f"{flows}/{{id}}", f"{flows}/{to_delete['id']}", AuditAction.DELETE, 204, params={"version": 1})

    missing = sorted(f"{m} {p}" for m, p in _audited_routes() - covered)
    assert missing == [], "add these writes to the scenario (or to NOT_IN_SCENARIO with a reason)"


def test_failed_writes_leave_no_audit_entry(analyst: As, db: Session) -> None:
    before = _count(db)
    assert analyst.post("/api/v1/counterparties", json=counterparty_body(country_code="ZZ")).status_code == 422
    assert analyst.post("/api/v1/deals", json=deal_body("0191f5a2-0000-7000-8000-000000000000")).status_code == 422
    assert _count(db) == before
