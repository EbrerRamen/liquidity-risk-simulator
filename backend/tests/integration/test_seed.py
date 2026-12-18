"""Loading the synthetic dataset (M2.5): within budget, consistent through the API, and safe to rerun."""

import time
from collections.abc import Callable
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AuditLog, CashFlow, Counterparty, SeedRun, SyntheticLabel, User
from app.models.enums import Role
from app.synthetic.config import SMALL, SeedConfig
from app.synthetic.generator import TARGET_CASH, generate
from app.synthetic.loader import DEMO_PASSWORD_ENV, SeedRefused, load
from tests.conftest import UserFactory

pytestmark = pytest.mark.integration


def test_small_seed_through_the_api(
    db: Session, api: TestClient, make_user: UserFactory, auth_headers: Callable[[User], dict[str, str]]
) -> None:
    dataset = generate(SMALL)
    result = load(db.connection(), dataset, SMALL)
    headers = auth_headers(make_user(Role.VIEWER))

    info = api.get("/api/v1/system/info", headers=headers).json()
    assert info["business_date"] == SMALL.reference_date.isoformat()

    # Every table landed whole, and the run is recorded with its fingerprint.
    assert db.scalar(select(func.count()).select_from(CashFlow)) == result.row_counts["cash_flows"]
    assert db.scalar(select(func.count()).select_from(Counterparty)) == SMALL.counterparties
    run = db.scalars(select(SeedRun)).one()
    assert run.config["dataset_hash"] == dataset.fingerprint() == result.fingerprint
    assert (
        db.scalar(select(func.count()).select_from(SyntheticLabel).where(SyntheticLabel.seed_run_id == run.id))
        == result.row_counts["synthetic_labels"]
    )
    assert db.scalars(select(AuditLog.entity_type).order_by(AuditLog.id.desc()).limit(1)).one() == "seed run"

    # Cash(T0) per currency comes out exactly as planned (§5.5).
    accounts = api.get("/api/v1/cash-accounts", params={"page_size": 10}, headers=headers).json()["items"]
    assert {a["currency_code"]: Decimal(a["current_balance"]) for a in accounts} == {c: Decimal(v) for c, v in TARGET_CASH.items()}

    # The screens' lists and summaries work over the seeded data.
    for url in (
        "/api/v1/counterparties",
        "/api/v1/deals",
        "/api/v1/cash-flows",
        "/api/v1/funding-sources",
        "/api/v1/liquid-assets",
        "/api/v1/currency-exposures",
    ):
        page = api.get(url, headers=headers).json()
        assert page["total"] > 0, url
    assert api.get("/api/v1/deals/summary", headers=headers).json()["live"] > 0
    assert len(api.get("/api/v1/fx-rates/latest", headers=headers).json()) == 6

    # The business date can't move back past the seeded history.
    admin = auth_headers(make_user(Role.ADMIN))
    assert api.get("/api/v1/system/settings", headers=admin).json()["earliest_business_date"] == SMALL.reference_date.isoformat()


def test_seeding_over_data_needs_reset(db: Session) -> None:
    load(db.connection(), generate(SMALL), SMALL)
    with pytest.raises(SeedRefused, match="--reset"):
        load(db.connection(), generate(SMALL), SMALL)
    again = load(db.connection(), generate(SMALL), SMALL, reset=True)
    assert db.scalar(select(func.count()).select_from(CashFlow)) == again.row_counts["cash_flows"]  # replaced, not doubled
    assert db.scalar(select(func.count()).select_from(SeedRun)) == 1


def test_users_and_the_audit_trail_survive_a_reseed(db: Session, make_user: UserFactory) -> None:
    user = make_user(Role.ADMIN)
    db.add(AuditLog(action="LOGIN", entity_type="user", entity_id=str(user.id), summary="before the seed"))
    db.flush()
    load(db.connection(), generate(SMALL), SMALL, reset=True)
    assert db.get(User, user.id) is not None
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.summary == "before the seed")) == 1


def test_demo_accounts_need_a_password_from_the_environment(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(DEMO_PASSWORD_ENV, raising=False)
    assert load(db.connection(), generate(SMALL), SMALL).demo_users == []
    monkeypatch.setenv(DEMO_PASSWORD_ENV, "a-demo-password-from-env")
    created = load(db.connection(), generate(SMALL), SMALL, reset=True).demo_users
    assert created == ["admin@lrs.local", "analyst@lrs.local", "viewer@lrs.local"]
    assert load(db.connection(), generate(SMALL), SMALL, reset=True).demo_users == []  # already there: left alone


def test_the_full_dataset_seeds_within_budget(db: Session) -> None:
    """M2.5 exit criterion: generate and load the default dataset in under 60 seconds."""
    started = time.perf_counter()
    config = SeedConfig()
    result = load(db.connection(), generate(config), config, reset=True)
    elapsed = time.perf_counter() - started
    assert elapsed < 60, f"seeding took {elapsed:.1f}s"
    assert 150_000 <= result.row_counts["cash_flows"] <= 200_000  # §3.5 target volumes
    assert 7_000 <= result.row_counts["money_market_deals"] <= 9_000
