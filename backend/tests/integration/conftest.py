"""Shared fixtures for the master-data API tests."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AppSettings, AuditLog, FxRate, User
from app.models.enums import FxRateSource, Role
from tests.conftest import UserFactory

#: A Thursday. Value dates in the tests are after it.
T0 = date(2026, 11, 12)


@pytest.fixture
def t0(db: Session) -> date:
    """Pin the business date, whatever day the migration ran."""
    row = db.get_one(AppSettings, 1)
    row.business_date = T0
    db.flush()
    return T0


@dataclass
class As:
    """Requests as one user: `analyst.post("/api/v1/deals", json=...)`."""

    client: TestClient
    headers: dict[str, str]
    user: User

    def get(self, url: str, **kw: Any) -> httpx2.Response:
        return self.client.get(url, headers=self.headers, **kw)

    def post(self, url: str, **kw: Any) -> httpx2.Response:
        return self.client.post(url, headers=self.headers, **kw)

    def patch(self, url: str, **kw: Any) -> httpx2.Response:
        return self.client.patch(url, headers=self.headers, **kw)

    def delete(self, url: str, **kw: Any) -> httpx2.Response:
        return self.client.delete(url, headers=self.headers, **kw)


@pytest.fixture
def as_role(api: TestClient, make_user: UserFactory, auth_headers: Callable[[User], dict[str, str]]) -> Callable[[Role], As]:
    def build(role: Role) -> As:
        user = make_user(role, name=f"Test {role.value.title().replace('_', ' ')}")
        return As(api, auth_headers(user), user)

    return build


@pytest.fixture
def viewer(as_role: Callable[[Role], As], t0: date) -> As:
    return as_role(Role.VIEWER)


@pytest.fixture
def analyst(as_role: Callable[[Role], As], t0: date) -> As:
    return as_role(Role.RISK_ANALYST)


@pytest.fixture
def admin(as_role: Callable[[Role], As], t0: date) -> As:
    return as_role(Role.ADMIN)


@pytest.fixture
def eur_rate(db: Session) -> None:
    """EUR at 1.08 USD, the only non-base rate the tests need."""
    db.add(FxRate(currency_code="EUR", rate_date=date(2026, 11, 11), rate_to_base="1.08", source=FxRateSource.SYNTHETIC))
    db.flush()


def last_audit(db: Session) -> AuditLog:
    entry = db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(1)).first()
    assert entry is not None
    return entry


def ok(response: httpx2.Response, status: int = 200) -> Any:
    assert response.status_code == status, response.text
    return response.json() if response.content else None


def counterparty_body(name: str = "Northbridge Capital Bank", **kw: Any) -> dict[str, Any]:
    return {"name": name, "counterparty_type": "BANK", "country_code": "GB", "credit_rating": "A+", "risk_classification": "LOW", **kw}


def deal_body(counterparty_id: str, **kw: Any) -> dict[str, Any]:
    """The golden USD term deposit: 10m at 5.25% ACT/360, 16 Nov 2026 to 16 Feb 2027."""
    return {
        "counterparty_id": counterparty_id,
        "currency_code": "USD",
        "deal_type": "TERM_DEPOSIT",
        "direction": "LEND",
        "principal": "10000000.00",
        "interest_rate": "0.0525",
        "day_count": "ACT_360",
        "deal_date": "2026-11-12",
        "value_date": "2026-11-16",
        "maturity_date": "2027-02-16",
        "interest_frequency": "AT_MATURITY",
        **kw,
    }
