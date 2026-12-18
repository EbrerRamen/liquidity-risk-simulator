"""GET /system/info and the settings endpoints (TECHNICAL_PLAN §4.3, A8)."""

from collections.abc import Callable
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AppSettings, AuditLog, FxRate, User
from app.models.enums import AuditAction, FxRateSource, Role
from tests.conftest import UserFactory

pytestmark = pytest.mark.integration

Headers = Callable[[User], dict[str, str]]


@pytest.fixture
def admin(make_user: UserFactory) -> User:
    return make_user(Role.ADMIN, name="Alex Admin")


@pytest.fixture
def known_settings(db: Session) -> AppSettings:
    """A fixed starting point, whatever date the migration ran on."""
    row = db.get_one(AppSettings, 1)
    row.business_date = date(2026, 11, 12)  # a Thursday
    db.flush()
    db.refresh(row)
    return row


def test_system_info_for_any_user(api: TestClient, make_user: UserFactory, auth_headers: Headers, known_settings: AppSettings) -> None:
    body = api.get("/api/v1/system/info", headers=auth_headers(make_user(Role.VIEWER))).json()
    assert body == {"version": "0.1.0", "business_date": "2026-11-12", "base_currency": "USD", "synthetic": True, "llm_available": False}


def test_settings_read(api: TestClient, admin: User, auth_headers: Headers, known_settings: AppSettings) -> None:
    body = api.get("/api/v1/system/settings", headers=auth_headers(admin)).json()
    assert body["business_date"] == "2026-11-12"
    assert body["min_liquidity_buffer"] == "0.00"  # quantised to USD minor units, as a string
    assert body["version"] == known_settings.version


def test_settings_update_is_audited(api: TestClient, db: Session, admin: User, auth_headers: Headers, known_settings: AppSettings) -> None:
    version = known_settings.version  # the API updates this same object in place
    patch = {"business_date": "2026-11-13", "min_liquidity_buffer": "650000000.00", "include_facilities_default": True, "version": version}
    response = api.patch("/api/v1/system/settings", json=patch, headers=auth_headers(admin))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["business_date"] == "2026-11-13"
    assert body["min_liquidity_buffer"] == "650000000.00"
    assert body["version"] == version + 1
    assert body["updated_by"] == "Alex Admin"

    entry = db.scalars(select(AuditLog).where(AuditLog.entity_type == "settings").order_by(AuditLog.id.desc())).first()
    assert entry is not None
    assert entry.action is AuditAction.UPDATE
    assert entry.actor_user_id == admin.id
    assert entry.summary.startswith("Moved the business date from 12 Nov 2026 to 13 Nov 2026")
    assert entry.changes == {
        "business_date": ["2026-11-12", "2026-11-13"],
        "min_liquidity_buffer": ["0.0000", "650000000.00"],
        "include_facilities_default": [False, True],
    }
    assert entry.request_id == response.headers["x-request-id"]


def test_an_unchanged_patch_writes_nothing(
    api: TestClient, db: Session, admin: User, auth_headers: Headers, known_settings: AppSettings
) -> None:
    before = db.scalar(select(AuditLog.id).order_by(AuditLog.id.desc()).limit(1))
    version = known_settings.version
    response = api.patch("/api/v1/system/settings", json={"business_date": "2026-11-12", "version": version}, headers=auth_headers(admin))
    assert response.json()["version"] == version
    assert db.scalar(select(AuditLog.id).order_by(AuditLog.id.desc()).limit(1)) == before


def test_a_stale_version_is_a_conflict(api: TestClient, admin: User, auth_headers: Headers, known_settings: AppSettings) -> None:
    response = api.patch(
        "/api/v1/system/settings",
        json={"include_facilities_default": True, "version": known_settings.version - 1},
        headers=auth_headers(admin),
    )
    assert response.status_code == 409
    assert response.json()["type"] == "https://lrs.local/problems/conflict"


def test_the_business_date_must_be_a_weekday(api: TestClient, admin: User, auth_headers: Headers, known_settings: AppSettings) -> None:
    response = api.patch(
        "/api/v1/system/settings", json={"business_date": "2026-11-14", "version": known_settings.version}, headers=auth_headers(admin)
    )
    assert response.status_code == 422
    assert response.json()["errors"] == [{"field": "business_date", "message": "14 Nov 2026 is a weekend; choose a business day"}]


def test_the_business_date_cannot_precede_recorded_activity(
    api: TestClient, db: Session, admin: User, auth_headers: Headers, known_settings: AppSettings
) -> None:
    db.add(FxRate(currency_code="EUR", rate_date=date(2026, 11, 10), rate_to_base="1.08", source=FxRateSource.SYNTHETIC))
    db.flush()
    response = api.patch(
        "/api/v1/system/settings", json={"business_date": "2026-11-09", "version": known_settings.version}, headers=auth_headers(admin)
    )
    assert response.status_code == 422
    assert response.json()["errors"][0]["message"] == "can't be before 10 Nov 2026, when an FX rate is recorded"
    assert api.get("/api/v1/system/settings", headers=auth_headers(admin)).json()["earliest_business_date"] == "2026-11-10"


@pytest.mark.parametrize(
    "patch",
    [{"min_liquidity_buffer": "-1"}, {"min_liquidity_buffer": "1.001"}, {"base_currency": "EUR"}, {}],
    ids=["negative buffer", "three decimals", "base currency is fixed", "no version"],
)
def test_bad_patches_are_rejected(
    api: TestClient, admin: User, auth_headers: Headers, known_settings: AppSettings, patch: dict[str, object]
) -> None:
    if patch:
        patch = {**patch, "version": known_settings.version}
    assert api.patch("/api/v1/system/settings", json=patch, headers=auth_headers(admin)).status_code == 422
