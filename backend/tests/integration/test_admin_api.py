"""FX rates, users, the audit log and reference lists (TECHNICAL_PLAN §4.3)."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import Conflict
from app.models import FxRate, RefreshToken, User
from app.models.enums import AuditAction, FxRateSource, Role
from app.schemas.admin import UserPatch
from app.services import users
from tests.conftest import TEST_PASSWORD
from tests.integration.conftest import As, counterparty_body, last_audit, ok

pytestmark = pytest.mark.integration

# ---------- reference ----------


def test_reference_lists(viewer: As) -> None:
    currencies = ok(viewer.get("/api/v1/currencies"))
    assert [c["code"] for c in currencies] == ["AUD", "CHF", "EUR", "GBP", "JPY", "SGD", "USD"]
    assert next(c for c in currencies if c["code"] == "JPY") == {
        "code": "JPY",
        "name": "Japanese yen",
        "minor_units": 0,
        "day_count": "ACT_365F",
    }
    assert {"code": "XV", "name": "Valoria (fictional)", "risk_tier": 4} in ok(viewer.get("/api/v1/countries"))


# ---------- FX rates ----------

FX = "/api/v1/fx-rates"


def seed_rates(db: Session, start: date, rates: list[str]) -> None:
    d = start
    for r in rates:
        while d.isoweekday() > 5:
            d += timedelta(days=1)
        db.add(FxRate(currency_code="EUR", rate_date=d, rate_to_base=Decimal(r), source=FxRateSource.SYNTHETIC))
        d += timedelta(days=1)
    db.flush()


def test_latest_with_change_and_trend(viewer: As, db: Session) -> None:
    db.add(FxRate(currency_code="EUR", rate_date=date(2026, 10, 9), rate_to_base=Decimal("1.0000"), source=FxRateSource.SYNTHETIC))
    seed_rates(db, date(2026, 11, 9), ["1.0500", "1.0600", "1.0800", "1.0900"])  # Mon 9 to Thu 12 Nov
    latest = ok(viewer.get(f"{FX}/latest"))
    assert latest == [
        {
            "currency_code": "EUR",
            "rate_to_base": "1.09000000",
            "rate_date": "2026-11-12",
            "source": "SYNTHETIC",
            "change_1d": "0.009259",  # 1.09 / 1.08 - 1
            "change_30d": "0.090000",  # against 9 Oct, the latest rate 30 days back
            "trend": ["1.00000000", "1.05000000", "1.06000000", "1.08000000", "1.09000000"],
        }
    ]
    assert ok(viewer.get(f"{FX}/latest", params={"as_of": "2026-11-10"}))[0]["rate_to_base"] == "1.06000000"
    history = ok(viewer.get(FX, params={"currency_code": "EUR", "from": "2026-11-10"}))
    assert [h["rate_date"] for h in history] == ["2026-11-12", "2026-11-11", "2026-11-10"]


def test_manual_rates(analyst: As, admin: As, db: Session) -> None:
    created = ok(analyst.post(FX, json={"currency_code": "EUR", "rate_date": "2026-11-12", "rate_to_base": "1.0812"}), 201)
    assert (created["source"], created["rate_to_base"], created["created_by"]) == ("MANUAL", "1.08120000", analyst.user.full_name)

    duplicate = analyst.post(FX, json={"currency_code": "EUR", "rate_date": "2026-11-12", "rate_to_base": "1.09"})
    assert duplicate.status_code == 409
    assert (
        duplicate.json()["errors"][0]["message"] == 'A manual rate of 1.0812 already exists for this date. Tick "Replace" to override it.'
    )

    replaced = ok(analyst.post(FX, json={"currency_code": "EUR", "rate_date": "2026-11-12", "rate_to_base": "1.09", "replace": True}), 201)
    assert (replaced["id"], replaced["rate_to_base"]) == (created["id"], "1.09000000")
    entry = last_audit(db)
    assert (entry.action, entry.summary) == (AuditAction.UPDATE, "Replaced EUR rate for 2026-11-12: 1.08120000 → 1.09000000")

    assert admin.delete(f"{FX}/{created['id']}").status_code == 204


@pytest.mark.parametrize(
    ("body", "field"),
    [({"currency_code": "USD"}, "currency_code"), ({"rate_date": "2026-11-14"}, "rate_date"), ({"rate_date": "2026-11-13"}, "rate_date")],
    ids=["base currency", "weekend", "after T0"],
)
def test_rate_rules(analyst: As, body: dict[str, str], field: str) -> None:
    response = analyst.post(FX, json={"currency_code": "EUR", "rate_date": "2026-11-12", "rate_to_base": "1.08", **body})
    assert [e["field"] for e in response.json()["errors"]] == [field]


def test_generated_rates_are_immutable(admin: As, db: Session) -> None:
    rate = FxRate(currency_code="EUR", rate_date=date(2026, 11, 12), rate_to_base=Decimal("1.08"), source=FxRateSource.SYNTHETIC)
    db.add(rate)
    db.flush()
    assert admin.delete(f"{FX}/{rate.id}").json()["title"] == "Generated rate"


# ---------- users ----------

USERS = "/api/v1/users"


def new_user(**kw: Any) -> dict[str, Any]:
    return {"email": "  Jordan.Ellis@LRS.test ", "full_name": "Jordan Ellis", "role": "RISK_ANALYST", "password": TEST_PASSWORD, **kw}


def test_create_user_and_sign_in(admin: As, api: TestClient) -> None:
    created = ok(admin.post(USERS, json=new_user()), 201)
    assert (created["email"], created["role"], created["is_active"], created["created_by"]) == (
        "jordan.ellis@lrs.test",
        "RISK_ANALYST",
        True,
        admin.user.full_name,
    )
    assert api.post("/api/v1/auth/login", json={"email": "jordan.ellis@lrs.test", "password": TEST_PASSWORD}).status_code == 200
    assert admin.post(USERS, json=new_user()).status_code == 409
    assert admin.post(USERS, json=new_user(email="x@lrs.test", password="short")).status_code == 422


def test_admins_cannot_lock_themselves_out(admin: As) -> None:
    me = f"{USERS}/{admin.user.id}"
    assert [e["field"] for e in admin.patch(me, json={"role": "VIEWER", "version": 1}).json()["errors"]] == ["role"]
    assert [e["field"] for e in admin.patch(me, json={"is_active": False, "version": 1}).json()["errors"]] == ["is_active"]


def test_the_last_admin_keeps_the_role(admin: As, db: Session) -> None:
    """Two admins demoting each other at once: the second request runs after the first commits.

    It was authorised while its caller was still an admin, so the service must check what's
    true now. Simulated by demoting the caller after authorisation.
    """
    for other in db.scalars(select(User).where(User.role == Role.ADMIN, User.is_active.is_(True), User.id != admin.user.id)):
        other.is_active = False  # leave this test's admin as the only active one
    caller = User(
        email="other.admin@lrs.test", full_name="Other Admin", password_hash="x", role=Role.RISK_ANALYST
    )  # was an admin a moment ago
    db.add(caller)
    db.flush()
    with pytest.raises(Conflict, match="only active admin"):
        users.update_user(db, admin.user.id, UserPatch(role=Role.VIEWER, version=admin.user.version), caller)
    with pytest.raises(Conflict, match="only active admin"):
        users.update_user(db, admin.user.id, UserPatch(is_active=False, version=admin.user.version), caller)


def test_deactivation_ends_sessions_and_reactivation_clears_the_lock(admin: As, api: TestClient, db: Session) -> None:
    created = ok(admin.post(USERS, json=new_user()), 201)
    api.post("/api/v1/auth/login", json={"email": "jordan.ellis@lrs.test", "password": TEST_PASSWORD})
    off = ok(admin.patch(f"{USERS}/{created['id']}", json={"is_active": False, "version": 1}))
    assert last_audit(db).summary == "Deactivated Jordan Ellis"
    assert db.scalars(select(RefreshToken).where(RefreshToken.user_id == created["id"], RefreshToken.revoked_at.is_(None))).all() == []
    on = ok(admin.patch(f"{USERS}/{created['id']}", json={"is_active": True, "version": off["version"]}))
    assert (on["is_active"], on["failed_login_count"], on["locked_until"]) == (True, 0, None)


def test_user_filters(admin: As, viewer: As) -> None:
    ok(admin.post(USERS, json=new_user()), 201)
    names = [u["full_name"] for u in ok(admin.get(USERS, params={"role": "RISK_ANALYST"}))["items"]]
    assert names == ["Jordan Ellis"]
    assert ok(admin.get(USERS, params={"q": "jordan"}))["total"] == 1
    assert viewer.get(USERS).status_code == 403


# ---------- audit log ----------

AUDIT = "/api/v1/audit-logs"


def test_audit_log_pages_by_cursor_and_filters(analyst: As, admin: As) -> None:
    for i in range(5):
        ok(analyst.post("/api/v1/counterparties", json=counterparty_body(name=f"Bank {i}")), 201)
    first = ok(admin.get(AUDIT, params={"limit": 2, "action": "CREATE"}))
    assert [e["summary"] for e in first["items"]] == ["Created Bank 4", "Created Bank 3"]
    assert first["items"][0]["actor_name"] == analyst.user.full_name
    second = ok(admin.get(AUDIT, params={"limit": 2, "action": "CREATE", "cursor": first["next_cursor"]}))
    assert [e["summary"] for e in second["items"]] == ["Created Bank 2", "Created Bank 1"]
    third = ok(admin.get(AUDIT, params={"limit": 2, "action": "CREATE", "cursor": second["next_cursor"], "actor": str(analyst.user.id)}))
    assert ([e["summary"] for e in third["items"]], third["next_cursor"]) == (["Created Bank 0"], None)
    assert admin.get(AUDIT, params={"cursor": "not-a-cursor"}).status_code == 422

    today = datetime.now(UTC).date().isoformat()  # the filter is on UTC days
    assert ok(admin.get(AUDIT, params={"entity_type": "counterparty", "from": today, "to": today}))["items"]
    assert ok(admin.get(AUDIT, params={"entity_type": "counterparty", "to": "2000-01-01"}))["items"] == []
    assert ok(admin.get(AUDIT, params={"entity_type": "settings"}))["items"] == []
