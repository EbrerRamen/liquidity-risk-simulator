"""Dashboard v1 (TECHNICAL_PLAN §4.3, §5, M3.4) over a small book whose figures can be checked by hand.

T0 = Thu 12 Nov 2026, base USD. EUR is 1.05 on 10 Nov, 1.08 on 11 Nov, 1.10 on T0. GBP has no rate.

Cash      USD 100m opened 1 Nov; settled -5m on 11 Nov and +20m on T0 (a 7m flow on the opening date
          doesn't count) -> 115m at T0, 95m on 11 Nov.  EUR 50m.  GBP 10m (no rate: left out of totals).
Bonds     USD 10m at 2% haircut -> 9.8m.  EUR 10m at 5% -> 9.5m.  EUR 5m encumbered -> 0.
Line      USD committed line 30m, 10m drawn (headroom 20m, only counted when facilities are included).
L0        USD 124.8m + EUR 59.5m x 1.10 = 190.25m.   Previous day: 104.8m + 59.5m x 1.08 = 169.06m.

Projected USD -30m on 13 Nov, -10m overdue (falls on day 1), +4m overdue inflow (excluded, memo),
          +8m on 16 Nov, -100m on 20 Nov, -1m on 30 Dec (day 48).  EUR +10m on 14 Nov (11m USD).
AL (14d)  day 1 150.25 · day 2 161.25 · day 4 169.25 · day 8 69.25 (the low).
Buffer    100m: first breach day 8 -> survival 7 days, funding requirement 30.75m.
SLCI 30   O = 140m, I = 19m (day 48 is outside the window) -> 190.25 / (140 - 19) = 1.572314.

Deals     Kestrel (HIGH): borrow USD 60m maturing 20 Nov.  Larkspur (LOW): lend EUR 20m maturing 13 Nov,
          borrow USD 40m maturing 15 Jan.  Cancelled deals don't count.  The line is provided by Kestrel.
Funding   Kestrel 60 + 10 = 70m, Larkspur 40m: HHI = (70² + 40²) / 110² = 0.537190, N_eff = 1.861538.
"""

from datetime import date, timedelta
from decimal import Decimal
from itertools import count
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.models import AppSettings, CashAccount, CashFlow, Counterparty, FundingSource, FxRate, LiquidAsset, MoneyMarketDeal
from app.models.enums import (
    AccountType,
    AssetClass,
    CashFlowCategory,
    CashFlowSource,
    CashFlowStatus,
    CounterpartyType,
    CreditRating,
    DayCount,
    DealDirection,
    DealStatus,
    DealType,
    FlowDirection,
    FundingType,
    FxRateSource,
    InterestFrequency,
    RiskBand,
)
from tests.integration.conftest import T0, As, ok

pytestmark = pytest.mark.integration

D = "/api/v1/dashboard"
IN, OUT = FlowDirection.IN, FlowDirection.OUT
_refs = count(1)


def day(n: int) -> date:
    return T0 + timedelta(days=n)


def m(x: str) -> Decimal:
    return Decimal(x) * 1_000_000


def flow(ccy: str, direction: FlowDirection, amount: str, expected: date, *, settled: date | None = None, **kw: Any) -> CashFlow:
    status = kw.pop("status", CashFlowStatus.SETTLED if settled else CashFlowStatus.PROJECTED)
    return CashFlow(
        transaction_reference=f"TX-{next(_refs):05d}",
        currency_code=ccy,
        direction=direction,
        category=CashFlowCategory.CUSTOMER,
        source=CashFlowSource.MANUAL,
        amount=m(amount),
        expected_date=expected,
        settled_amount=m(amount) if settled else None,
        actual_date=settled,
        status=status,
    )


def counterparty(name: str, band: RiskBand, **kw: Any) -> Counterparty:
    return Counterparty(
        name=name,
        counterparty_type=kw.pop("type", CounterpartyType.BANK),
        country_code="GB",
        credit_rating=CreditRating.A,
        risk_classification=band,
        **kw,
    )


def deal(cp: Counterparty, direction: DealDirection, ccy: str, principal: str, maturity: date, **kw: Any) -> MoneyMarketDeal:
    return MoneyMarketDeal(
        deal_reference=f"MMD-T-{next(_refs):04d}",
        counterparty_id=cp.id,
        currency_code=ccy,
        deal_type=DealType.TERM_DEPOSIT,
        direction=direction,
        principal=m(principal),
        interest_rate=Decimal("0.04"),
        day_count=DayCount.ACT_360,
        deal_date=date(2026, 10, 1),
        value_date=date(2026, 10, 1),
        maturity_date=maturity,
        interest_frequency=InterestFrequency.AT_MATURITY,
        settlement_status=kw.pop("status", DealStatus.SETTLED),
    )


@pytest.fixture
def book(db: Session, t0: date) -> dict[str, Any]:
    for d, rate in ((date(2026, 11, 10), "1.05"), (date(2026, 11, 11), "1.08"), (T0, "1.10")):
        db.add(FxRate(currency_code="EUR", rate_date=d, rate_to_base=Decimal(rate), source=FxRateSource.SYNTHETIC))
    opened = date(2026, 11, 1)
    for ccy, balance in (("USD", "100"), ("EUR", "50"), ("GBP", "10")):
        db.add(
            CashAccount(
                currency_code=ccy, name=f"{ccy} nostro", account_type=AccountType.NOSTRO, opening_balance=m(balance), opening_date=opened
            )
        )

    kestrel = counterparty("Kestrel Bank", RiskBand.HIGH)
    larkspur = counterparty("Larkspur Holdings", RiskBand.LOW, type=CounterpartyType.CORPORATE)
    issuer = counterparty("Ostrava Treasury", RiskBand.CRITICAL, type=CounterpartyType.SOVEREIGN)
    db.add_all([kestrel, larkspur, issuer])
    db.flush()

    db.add_all(
        [
            LiquidAsset(
                security_id="XS-T-1",
                name="UST",
                asset_class=AssetClass.GOVT_BOND,
                currency_code="USD",
                issuer_counterparty_id=issuer.id,
                market_value=m("10"),
                haircut=Decimal("0.02"),
                maturity_date=date(2030, 1, 1),
            ),
            LiquidAsset(
                security_id="XS-T-2",
                name="Bund",
                asset_class=AssetClass.SUPRANATIONAL,
                currency_code="EUR",
                market_value=m("10"),
                haircut=Decimal("0.05"),
                maturity_date=date(2030, 1, 1),
            ),
            LiquidAsset(
                security_id="XS-T-3",
                name="Pledged",
                asset_class=AssetClass.GOVT_BOND,
                currency_code="EUR",
                market_value=m("5"),
                haircut=Decimal("0.02"),
                is_encumbered=True,
                maturity_date=date(2030, 1, 1),
            ),
            FundingSource(
                name="Kestrel line",
                funding_type=FundingType.COMMITTED_LINE,
                currency_code="USD",
                counterparty_id=kestrel.id,
                available_amount=m("30"),
                utilized_amount=m("10"),
            ),
            # Cash history and actual flows
            flow("USD", IN, "7", opened, settled=opened),
            flow("USD", OUT, "5", day(-1), settled=day(-1)),
            flow("USD", IN, "20", T0, settled=T0),
            # Projections
            flow("USD", OUT, "30", day(1)),
            flow("USD", OUT, "10", day(-2)),
            flow("USD", IN, "4", day(-1)),
            flow("USD", IN, "8", day(4)),
            flow("USD", OUT, "100", day(8)),
            flow("USD", OUT, "1", day(48)),
            flow("USD", OUT, "999", day(1), status=CashFlowStatus.CANCELLED),
            flow("EUR", IN, "10", day(2)),
            kestrel_borrow := deal(kestrel, DealDirection.BORROW, "USD", "60", day(8)),
            deal(larkspur, DealDirection.LEND, "EUR", "20", day(1), status=DealStatus.PENDING),
            deal(larkspur, DealDirection.BORROW, "USD", "40", date(2027, 1, 15)),
            deal(kestrel, DealDirection.BORROW, "USD", "500", day(1), status=DealStatus.CANCELLED),
        ]
    )
    settings = db.get_one(AppSettings, 1)
    settings.min_liquidity_buffer = m("100")
    db.flush()
    return {"kestrel": kestrel, "larkspur": larkspur, "kestrel_borrow": kestrel_borrow.deal_reference}


def test_kpis_consolidated(viewer: As, book: dict[str, Any]) -> None:
    k = ok(viewer.get(f"{D}/kpis", params={"horizon_days": 14}))
    assert (k["as_of"], k["currency"], k["consolidated"], k["facilities_included"]) == ("2026-11-12", "USD", True, False)
    assert k["available_liquidity"] == "190250000.00"
    assert k["available_liquidity_previous"] == "169060000.00"
    assert k["opening_breakdown"] == {"cash": "170000000.00", "securities": "20250000.00", "facilities": "0.00"}
    assert (k["expected_inflows"], k["expected_outflows"], k["net_cash_flow"]) == ("19000000.00", "140000000.00", "-121000000.00")
    assert k["maturities"] == {"count": 2, "borrow": "60000000.00", "lend": "22000000.00"}
    assert k["slci_30d"] == "1.572314"
    assert k["slci_30d_previous"] is None
    assert k["survival"] == {
        "min_buffer": "100000000.00",
        "survival_days": 7,
        "first_breach_date": "2026-11-20",
        "min_available_liquidity": "69250000.00",
        "min_date": "2026-11-20",
        "funding_requirement": "30750000.00",
    }
    assert k["high_risk_counterparties"] == {"count": 2, "total": 3, "assessed": 0, "disagreements": 0}
    assert k["active_scenarios"] is None
    assert k["overdue_inflows"] == {"count": 1, "amount": "4000000.00"}


def test_kpis_in_one_currency_use_its_own_units_and_skip_the_buffer(viewer: As, book: dict[str, Any]) -> None:
    k = ok(viewer.get(f"{D}/kpis", params={"horizon_days": 14, "currency": "eur"}))
    assert (k["currency"], k["consolidated"], k["survival"]) == ("EUR", False, None)
    assert (k["available_liquidity"], k["available_liquidity_previous"]) == ("59500000.00", "59500000.00")
    assert (k["expected_inflows"], k["expected_outflows"]) == ("10000000.00", "0.00")
    assert k["maturities"] == {"count": 1, "borrow": "0.00", "lend": "20000000.00"}
    assert k["slci_30d"] is None  # nothing flows out
    assert k["overdue_inflows"] == {"count": 0, "amount": "0.00"}


def test_committed_headroom_counts_when_facilities_are_included(viewer: As, book: dict[str, Any], db: Session) -> None:
    db.get_one(AppSettings, 1).include_facilities_default = True
    db.flush()
    k = ok(viewer.get(f"{D}/kpis"))
    assert (k["facilities_included"], k["opening_breakdown"]["facilities"], k["available_liquidity"]) == (
        True,
        "20000000.00",
        "210250000.00",
    )


def test_projection_walks_from_l0(viewer: As, book: dict[str, Any]) -> None:
    p = ok(viewer.get(f"{D}/cash-flow-projection", params={"horizon_days": 14}))
    assert (p["opening_liquidity"], p["min_buffer"], p["first_breach_date"]) == ("190250000.00", "100000000.00", "2026-11-20")
    assert p["min"] == {"date": "2026-11-20", "value": "69250000.00"}
    series = {x["date"]: x for x in p["series"]}
    assert sorted(series)[::13] == ["2026-11-13", "2026-11-26"]
    assert series["2026-11-13"] == {
        "date": "2026-11-13",
        "inflows": "0.00",
        "outflows": "40000000.00",  # 30m due plus the 10m overdue outflow
        "net": "-40000000.00",
        "available_liquidity": "150250000.00",
    }
    assert [series[d]["available_liquidity"] for d in ("2026-11-14", "2026-11-16", "2026-11-20", "2026-11-26")] == [
        "161250000.00",
        "169250000.00",
        "69250000.00",
        "69250000.00",
    ]


def test_cash_history_converts_each_day_at_that_days_rate(viewer: As, book: dict[str, Any]) -> None:
    h = ok(viewer.get(f"{D}/liquidity-history", params={"lookback_days": 3}))
    # USD 100 / 95 / 115; EUR 50 at 1.05 / 1.08 / 1.10.
    assert h["series"] == [
        {"date": "2026-11-10", "cash": "152500000.00"},
        {"date": "2026-11-11", "cash": "149000000.00"},
        {"date": "2026-11-12", "cash": "170000000.00"},
    ]
    usd = ok(viewer.get(f"{D}/liquidity-history", params={"lookback_days": 3, "currency": "USD"}))
    assert [x["cash"] for x in usd["series"]] == ["100000000.00", "95000000.00", "115000000.00"]


def test_inflows_outflows_split_actual_and_projected(viewer: As, book: dict[str, Any]) -> None:
    f = ok(viewer.get(f"{D}/inflows-outflows", params={"lookback_days": 3, "horizon_days": 14, "currency": "USD"}))
    assert f["granularity"] == "day"
    actual = [b for b in f["buckets"] if b["kind"] == "actual"]
    projected = [b for b in f["buckets"] if b["kind"] == "projected"]
    assert [(b["start"], b["inflows"], b["outflows"]) for b in actual] == [
        ("2026-11-10", "0.00", "0.00"),
        ("2026-11-11", "0.00", "5000000.00"),
        ("2026-11-12", "20000000.00", "0.00"),
    ]
    assert (len(projected), projected[0]["outflows"]) == (14, "40000000.00")

    w = ok(viewer.get(f"{D}/inflows-outflows", params={"lookback_days": 10, "horizon_days": 14, "granularity": "week"}))
    # Actual weeks anchor back from T0 (a 3-day stub first), projected weeks forward from it.
    assert [(b["kind"], b["start"], b["end"]) for b in w["buckets"]] == [
        ("actual", "2026-11-03", "2026-11-05"),
        ("actual", "2026-11-06", "2026-11-12"),
        ("projected", "2026-11-13", "2026-11-19"),
        ("projected", "2026-11-20", "2026-11-26"),
    ]
    assert w["buckets"][2]["net"] == "-21000000.00"  # -40 + 11 + 8


def test_maturity_ladder_stops_at_the_horizon(viewer: As, book: dict[str, Any]) -> None:
    ladder = ok(viewer.get(f"{D}/maturity-schedule", params={"horizon_days": 10}))["buckets"]
    assert [(b["bucket"], b["from_day"], b["to_day"]) for b in ladder] == [("O/N", 1, 1), ("2\u20137d", 2, 7), ("8\u201314d", 8, 10)]
    assert (ladder[0]["lend"], ladder[0]["lend_count"], ladder[2]["borrow"], ladder[2]["borrow_count"]) == (
        "22000000.00",
        1,
        "60000000.00",
        1,
    )


def test_currency_distribution_shows_unconverted_currencies_last(viewer: As, book: dict[str, Any]) -> None:
    c = ok(viewer.get(f"{D}/currency-distribution"))
    assert c["total"] == "190250000.00"
    assert c["items"] == [
        {"currency": "USD", "amount": "124800000.00", "amount_base": "124800000.00", "share": "0.655979"},
        {"currency": "EUR", "amount": "59500000.00", "amount_base": "65450000.00", "share": "0.344021"},
        {"currency": "GBP", "amount": "10000000.00", "amount_base": None, "share": None},
    ]


def test_funding_concentration(viewer: As, book: dict[str, Any]) -> None:
    c = ok(viewer.get(f"{D}/counterparty-concentration", params={"basis": "funding", "top": 1}))
    assert (c["total"], c["hhi"], c["effective_n"], c["top_share_1"], c["top_share_5"]) == (
        "110000000.00",
        "0.537190",
        "1.861538",
        "0.636364",
        "1.000000",
    )
    assert [(i["name"], i["exposure"], i["share"], i["band"]) for i in c["items"]] == [("Kestrel Bank", "70000000.00", "0.636364", "HIGH")]
    assert c["others"] == {"count": 1, "exposure": "40000000.00", "share": "0.363636"}

    credit = ok(viewer.get(f"{D}/counterparty-concentration", params={"basis": "credit"}))
    # Lending to Larkspur (EUR 20m at 1.10) and the bond Ostrava issued (market value, before haircut).
    assert [(i["name"], i["exposure"]) for i in credit["items"]] == [
        ("Larkspur Holdings", "22000000.00"),
        ("Ostrava Treasury", "10000000.00"),
    ]


def test_risk_distribution_and_upcoming_maturities(viewer: As, book: dict[str, Any]) -> None:
    r = ok(viewer.get(f"{D}/risk-distribution"))
    assert r == {
        "total": 3,
        "assessed": 0,
        "model": {"LOW": 0, "MEDIUM": 0, "HIGH": 0, "CRITICAL": 0},
        "analyst": {"LOW": 1, "MEDIUM": 0, "HIGH": 1, "CRITICAL": 1},
        "disagreements": 0,
        "anomalies": [],
    }
    u = ok(viewer.get(f"{D}/upcoming-maturities", params={"limit": 1}))
    assert u["total"] == 2
    (first,) = u["items"]
    assert (first["counterparty"], first["direction"], first["currency"], first["principal"], first["principal_base"]) == (
        "Larkspur Holdings",
        "LEND",
        "EUR",
        "20000000.00",
        "22000000.00",
    )


def test_findings(viewer: As, book: dict[str, Any]) -> None:
    found = {f["id"]: f for f in ok(viewer.get(f"{D}/findings", params={"horizon_days": 14}))}
    assert list(found) == ["breach", "largest-outflow", "single-name", "overdue"]
    assert found["breach"]["severity"] == "critical"
    assert found["breach"]["detail"] == (
        "Available liquidity falls below the 100.0m USD minimum buffer on day 8, "
        "reaching 69.3m USD on 20 Nov. Funding requirement 30.8m USD."
    )
    borrow = book["kestrel_borrow"]
    assert found["largest-outflow"]["title"] == "Largest net outflow on 20 Nov"
    assert found["largest-outflow"]["detail"] == f"Net \u2212100.0m USD driven by {borrow} (Kestrel Bank)."
    assert found["single-name"]["detail"] == "Kestrel Bank 63.6% · Larkspur Holdings 36.4%"
    assert found["overdue"]["title"] == "1 overdue inflow excluded"


def test_an_empty_book_has_no_ratios(viewer: As) -> None:
    k = ok(viewer.get(f"{D}/kpis"))
    assert (k["available_liquidity"], k["slci_30d"], k["survival"]["survival_days"]) == ("0.00", None, None)
    c = ok(viewer.get(f"{D}/counterparty-concentration"))
    assert (c["hhi"], c["effective_n"], c["items"], c["others"]["count"]) == (None, None, [], 0)
    assert ok(viewer.get(f"{D}/findings")) == []


@pytest.mark.parametrize(
    ("path", "params"),
    [
        ("kpis", {"currency": "XYZ"}),
        ("kpis", {"currency": "EURO"}),
        ("kpis", {"horizon_days": 0}),
        ("liquidity-history", {"lookback_days": 366}),
        ("counterparty-concentration", {"basis": "market"}),
    ],
)
def test_bad_parameters_are_422(viewer: As, path: str, params: dict[str, Any]) -> None:
    assert viewer.get(f"{D}/{path}", params=params).status_code == 422
