"""Sign-in, lockout, refresh rotation and sign-out, through the API (TECHNICAL_PLAN §4.2)."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.auth import REFRESH_COOKIE
from app.models import AuditLog, RefreshToken, User
from app.models.enums import AuditAction, Role
from tests.conftest import TEST_PASSWORD, UserFactory

pytestmark = pytest.mark.integration

REFRESH_HEADERS = {"X-Requested-With": "lrs-web"}


def login(api: TestClient, email: str, password: str = TEST_PASSWORD) -> httpx2.Response:
    return api.post("/api/v1/auth/login", json={"email": email, "password": password})


def audit_actions(db: Session, user: User) -> list[str]:
    return list(db.scalars(select(AuditLog.action).where(AuditLog.entity_id == str(user.id)).order_by(AuditLog.id)))


# ---------- sign-in ----------


def test_sign_in_returns_a_token_and_sets_the_refresh_cookie(api: TestClient, db: Session, make_user: UserFactory) -> None:
    user = make_user(Role.RISK_ANALYST, email="riley@lrs.test", name="Riley Analyst")
    response = api.post("/api/v1/auth/login", json={"email": "  Riley@LRS.test ", "password": TEST_PASSWORD})
    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 900
    assert body["user"] == {"id": str(user.id), "name": "Riley Analyst", "email": "riley@lrs.test", "role": "RISK_ANALYST"}
    assert response.headers["cache-control"] == "no-store"

    cookie = response.headers["set-cookie"]
    assert f"{REFRESH_COOKIE}=" in cookie
    assert "HttpOnly" in cookie
    assert "SameSite=strict" in cookie
    assert "Path=/api/v1/auth" in cookie

    me = api.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200
    assert me.json()["role"] == "RISK_ANALYST"

    db.refresh(user)
    assert user.last_login_at is not None
    assert user.version == 1  # sign-in bookkeeping doesn't count as an edit
    assert audit_actions(db, user) == [AuditAction.LOGIN]


def test_a_wrong_password_is_counted_and_audited(api: TestClient, db: Session, make_user: UserFactory) -> None:
    user = make_user()
    response = login(api, user.email, "wrong-password-123")
    assert response.status_code == 401
    assert response.json()["type"] == "https://lrs.local/problems/invalid-credentials"
    db.refresh(user)
    assert user.failed_login_count == 1
    assert audit_actions(db, user) == [AuditAction.LOGIN_FAILED]


def test_an_unknown_email_gets_the_same_answer(api: TestClient) -> None:
    response = login(api, "nobody@lrs.test")
    assert response.status_code == 401
    assert response.json()["detail"] == "The email or password is incorrect."


def test_five_failures_lock_the_account(api: TestClient, db: Session, make_user: UserFactory) -> None:
    user = make_user()
    statuses = [login(api, user.email, "wrong-password-123").status_code for _ in range(5)]
    assert statuses == [401, 401, 401, 401, 423]

    # Even the right password is refused while locked.
    locked = login(api, user.email)
    assert locked.status_code == 423
    assert "locked_until" in locked.json()

    db.refresh(user)
    assert user.locked_until is not None
    assert user.locked_until > datetime.now(UTC) + timedelta(minutes=14)


def test_the_lock_expires(api: TestClient, db: Session, make_user: UserFactory) -> None:
    user = make_user()
    user.locked_until = datetime.now(UTC) - timedelta(seconds=1)
    db.flush()
    assert login(api, user.email).status_code == 200


def test_a_deactivated_account_cannot_sign_in(api: TestClient, make_user: UserFactory) -> None:
    user = make_user(is_active=False)
    response = login(api, user.email)
    assert response.status_code == 403
    assert response.json()["type"] == "https://lrs.local/problems/account-inactive"


def test_a_deactivated_account_loses_access_at_once(
    api: TestClient, db: Session, make_user: UserFactory, auth_headers: Callable[[User], dict[str, str]]
) -> None:
    user = make_user()
    headers = auth_headers(user)
    assert api.get("/api/v1/auth/me", headers=headers).status_code == 200
    user.is_active = False
    db.flush()
    assert api.get("/api/v1/auth/me", headers=headers).status_code == 401


# ---------- refresh ----------


def test_refresh_rotates_the_cookie(api: TestClient, db: Session, make_user: UserFactory) -> None:
    user = make_user()
    login(api, user.email)
    first = api.cookies[REFRESH_COOKIE]

    response = api.post("/api/v1/auth/refresh", headers=REFRESH_HEADERS)
    assert response.status_code == 200
    assert response.json()["user"]["id"] == str(user.id)
    second = api.cookies[REFRESH_COOKIE]
    assert second != first

    tokens = db.scalars(select(RefreshToken).where(RefreshToken.user_id == user.id)).all()
    assert len(tokens) == 2
    assert sum(t.revoked_at is None for t in tokens) == 1


def test_refresh_needs_the_custom_header(api: TestClient, make_user: UserFactory) -> None:
    user = make_user()
    login(api, user.email)
    response = api.post("/api/v1/auth/refresh")
    assert response.status_code == 403
    assert response.json()["type"] == "https://lrs.local/problems/csrf"


def test_refresh_without_a_session(api: TestClient) -> None:
    response = api.post("/api/v1/auth/refresh", headers=REFRESH_HEADERS)
    assert response.status_code == 401


def test_reusing_a_rotated_token_ends_every_session(api: TestClient, db: Session, make_user: UserFactory) -> None:
    user = make_user()
    login(api, user.email)
    stolen = api.cookies[REFRESH_COOKIE]
    api.post("/api/v1/auth/refresh", headers=REFRESH_HEADERS)  # the real user rotates it

    api.cookies.clear()
    api.cookies.set(REFRESH_COOKIE, stolen, path="/api/v1/auth")
    replay = api.post("/api/v1/auth/refresh", headers=REFRESH_HEADERS)
    assert replay.status_code == 401
    assert f'{REFRESH_COOKIE}=""' in replay.headers["set-cookie"] or "Max-Age=0" in replay.headers["set-cookie"]

    active = db.scalars(select(RefreshToken).where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))).all()
    assert active == []  # the real user's new token is gone too


def test_an_expired_refresh_token_is_refused(api: TestClient, db: Session, make_user: UserFactory) -> None:
    user = make_user()
    login(api, user.email)
    for token in db.scalars(select(RefreshToken).where(RefreshToken.user_id == user.id)):
        token.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.flush()
    assert api.post("/api/v1/auth/refresh", headers=REFRESH_HEADERS).status_code == 401


# ---------- sign-out ----------


def test_sign_out_revokes_the_session(api: TestClient, db: Session, make_user: UserFactory) -> None:
    user = make_user()
    login(api, user.email)
    cookie = api.cookies[REFRESH_COOKIE]

    response = api.post("/api/v1/auth/logout")
    assert response.status_code == 204
    assert db.scalars(select(RefreshToken).where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))).all() == []

    api.cookies.set(REFRESH_COOKIE, cookie, path="/api/v1/auth")
    assert api.post("/api/v1/auth/refresh", headers=REFRESH_HEADERS).status_code == 401


def test_sign_out_without_a_session_is_harmless(api: TestClient) -> None:
    assert api.post("/api/v1/auth/logout").status_code == 204
