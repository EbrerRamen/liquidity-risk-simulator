"""Counterparty endpoints: CRUD, filters, sorting, paging, exposure, export (TECHNICAL_PLAN §4.3)."""

import csv
import io
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import CounterpartyRatingHistory, FundingSource
from app.models.enums import AuditAction, FundingType
from tests.integration.conftest import As, counterparty_body, deal_body, last_audit, ok

pytestmark = pytest.mark.integration
URL = "/api/v1/counterparties"


def test_create_and_read(analyst: As, viewer: As, db: Session) -> None:
    created = ok(analyst.post(URL, json=counterparty_body(name="  Kestrel Bank AG ")), 201)
    assert created["name"] == "Kestrel Bank AG"
    assert created["version"] == 1
    assert created["created_by"] == analyst.user.full_name
    assert created["is_synthetic"] is False

    assert ok(viewer.get(f"{URL}/{created['id']}"))["name"] == "Kestrel Bank AG"
    assert ok(viewer.get(f"{URL}/{created['id']}/rating-history")) == [{"credit_rating": "A+", "effective_date": "2026-11-12"}]
    entry = last_audit(db)
    assert entry.action is AuditAction.CREATE
    assert entry.summary == "Created Kestrel Bank AG"


def test_names_are_unique_ignoring_case(analyst: As) -> None:
    ok(analyst.post(URL, json=counterparty_body()), 201)
    response = analyst.post(URL, json=counterparty_body(name="NORTHBRIDGE capital bank"))
    assert response.status_code == 409
    assert response.json()["errors"] == [{"field": "name", "message": "A counterparty with this name already exists"}]


@pytest.mark.parametrize(
    ("body", "field"),
    [
        (counterparty_body(country_code="ZZ"), "country_code"),
        (counterparty_body(name="x"), "name"),
        (counterparty_body(credit_rating="AAAA"), "credit_rating"),
    ],
    ids=["unknown country", "short name", "unknown rating"],
)
def test_invalid_input(analyst: As, body: dict[str, object], field: str) -> None:
    response = analyst.post(URL, json=body)
    assert response.status_code == 422
    assert [e["field"] for e in response.json()["errors"]] == [field]


def test_update_records_the_diff_and_the_rating(analyst: As, db: Session) -> None:
    cp = ok(analyst.post(URL, json=counterparty_body()), 201)
    updated = ok(analyst.patch(f"{URL}/{cp['id']}", json={"credit_rating": "BBB", "risk_classification": "MEDIUM", "version": 1}))
    assert updated["version"] == 2
    assert updated["credit_rating"] == "BBB"
    entry = last_audit(db)
    assert entry.action is AuditAction.UPDATE
    assert entry.changes == {"credit_rating": ["A+", "BBB"], "risk_classification": ["LOW", "MEDIUM"]}
    # Same business date: the new rating replaces the day's entry (one per day, A14).
    ratings = db.scalars(select(CounterpartyRatingHistory.credit_rating).where(CounterpartyRatingHistory.counterparty_id == cp["id"])).all()
    assert [r.value for r in ratings] == ["BBB"]


def test_a_stale_update_is_a_conflict(analyst: As) -> None:
    cp = ok(analyst.post(URL, json=counterparty_body()), 201)
    ok(analyst.patch(f"{URL}/{cp['id']}", json={"risk_classification": "HIGH", "version": 1}))
    response = analyst.patch(f"{URL}/{cp['id']}", json={"risk_classification": "LOW", "version": 1})
    assert response.status_code == 409
    assert response.json()["detail"] == f"This counterparty was updated by {analyst.user.full_name} after you opened it."


def test_list_filters_sorts_and_pages(analyst: As, viewer: As) -> None:
    for name, kind, rating, active in [
        ("Alpha Bank", "BANK", "AA", True),
        ("Beta Corp", "CORPORATE", "BBB", True),
        ("Gamma Fund", "FUND", "A", True),
        ("Delta Old", "BANK", "B", False),
    ]:
        ok(analyst.post(URL, json=counterparty_body(name=name, counterparty_type=kind, credit_rating=rating, is_active=active)), 201)

    def names(page: dict[str, list[dict[str, str]]]) -> list[str]:
        return [i["name"] for i in page["items"]]

    assert names(ok(viewer.get(URL))) == ["Alpha Bank", "Beta Corp", "Gamma Fund"]  # active only, by name
    assert names(ok(viewer.get(URL, params={"status": "inactive"}))) == ["Delta Old"]
    assert names(ok(viewer.get(URL, params={"counterparty_type": "BANK,FUND"}))) == ["Alpha Bank", "Gamma Fund"]
    assert names(ok(viewer.get(URL, params={"q": "corp"}))) == ["Beta Corp"]
    # Ratings sort by credit quality, not alphabetically: AA, A, BBB.
    assert names(ok(viewer.get(URL, params={"sort": "credit_rating"}))) == ["Alpha Bank", "Gamma Fund", "Beta Corp"]
    assert names(ok(viewer.get(URL, params={"sort": "-credit_rating"}))) == ["Beta Corp", "Gamma Fund", "Alpha Bank"]

    page = ok(viewer.get(URL, params={"page_size": 2, "page": 9}))  # past the end: clamps to the last page
    assert (page["total"], page["page"], names(page)) == (3, 2, ["Gamma Fund"])

    bad = viewer.get(URL, params={"sort": "password_hash"})
    assert bad.status_code == 422
    assert bad.json()["errors"][0]["field"] == "sort"


def test_model_band_filters_match_nothing_until_assessments_exist(analyst: As, viewer: As) -> None:
    ok(analyst.post(URL, json=counterparty_body()), 201)
    assert ok(viewer.get(URL, params={"model_band": "HIGH"}))["total"] == 0
    assert ok(viewer.get(URL, params={"disagreement": "true"}))["total"] == 0
    assert ok(viewer.get(URL))["items"][0]["latest_assessment"] is None


def test_exposure_in_the_base_currency(analyst: As, viewer: As, db: Session, eur_rate: None) -> None:
    cp = ok(analyst.post(URL, json=counterparty_body()), 201)
    ok(analyst.post("/api/v1/deals", json=deal_body(cp["id"])), 201)  # lend 10m USD: credit
    ok(
        analyst.post("/api/v1/deals", json=deal_body(cp["id"], direction="BORROW", currency_code="EUR", principal="2000000.00")), 201
    )  # funding
    db.add(
        FundingSource(
            name="Test line",
            funding_type=FundingType.COMMITTED_LINE,
            currency_code="EUR",
            counterparty_id=cp["id"],
            available_amount=Decimal(5_000_000),
            utilized_amount=Decimal(1_000_000),
        )
    )
    db.flush()

    item = ok(viewer.get(URL))["items"][0]
    # Funding: 2m EUR borrowed + 1m EUR drawn, at 1.08 = 3.24m USD. Credit: 10m USD lent.
    assert item["exposure"] == {"funding": "3240000.00", "credit": "10000000.00", "currency": "USD"}
    assert item["open_deals"] == 2
    summary = ok(viewer.get(f"{URL}/{cp['id']}/summary"))
    assert summary["exposure"] == item["exposure"]
    assert summary["cash_flows"] == 6
    assert summary["payment_behaviour"] == {
        "window_days": 180,
        "settled": 0,
        "on_time_rate": "0.0000",
        "avg_delay_days": "0.0",
        "failed": 0,
    }


def test_delete_is_refused_while_referenced(analyst: As, admin: As, db: Session) -> None:
    cp = ok(analyst.post(URL, json=counterparty_body()), 201)
    ok(analyst.post("/api/v1/deals", json=deal_body(cp["id"])), 201)
    refused = admin.delete(f"{URL}/{cp['id']}", params={"version": 1})
    assert refused.status_code == 409
    assert (
        refused.json()["detail"]
        == "Northbridge Capital Bank is referenced by 1 deal and 3 cash flows. Deactivate it instead, so history stays intact."
    )


def test_delete(analyst: As, admin: As, viewer: As, db: Session) -> None:
    cp = ok(analyst.post(URL, json=counterparty_body()), 201)
    assert admin.delete(f"{URL}/{cp['id']}", params={"version": 1}).status_code == 204
    assert viewer.get(f"{URL}/{cp['id']}").status_code == 404
    entry = last_audit(db)
    assert entry.action is AuditAction.DELETE
    assert entry.summary == "Deleted Northbridge Capital Bank"


def test_export_is_a_safe_csv_and_audited(analyst: As, viewer: As, db: Session) -> None:
    ok(analyst.post(URL, json=counterparty_body(name='=HYPERLINK("http://evil")')), 201)
    ok(analyst.post(URL, json=counterparty_body(name="Plain, Name & Co")), 201)
    response = viewer.get(f"{URL}/export.csv", params={"sort": "name"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["content-disposition"] == 'attachment; filename="counterparties_2026-11-12.csv"'
    assert response.headers["x-row-count"] == "2"
    rows = list(csv.reader(io.StringIO(response.text)))
    assert rows[0][:3] == ["id", "name", "counterparty_type"]
    assert {r[1] for r in rows[1:]} == {'\'=HYPERLINK("http://evil")', "Plain, Name & Co"}  # the formula is defused, the comma survives
    entry = last_audit(db)
    assert (entry.action, entry.summary, entry.actor_user_id) == (AuditAction.EXPORT, "Exported 2 counterparties (CSV)", viewer.user.id)


def test_unknown_counterparty_is_404(viewer: As) -> None:
    assert viewer.get(f"{URL}/0191f5a2-0000-7000-8000-000000000000").status_code == 404
