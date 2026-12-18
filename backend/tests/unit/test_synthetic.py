"""The synthetic generator: reproducible (M2.5 exit criterion) and internally consistent (§6.1)."""

import os
import subprocess
import sys
from collections import Counter
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.engines.schedule import ScheduleInput, build_schedule
from app.models.enums import CashFlowCategory, CashFlowSource, CashFlowStatus, DealStatus, FlowDirection
from app.synthetic.config import SMALL
from app.synthetic.generator import COLUMNS, TARGET_CASH, Dataset, generate, isin, minor_units

BACKEND = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def ds() -> Dataset:
    return generate(SMALL)


def rows(ds: Dataset, table: str) -> list[dict[str, Any]]:
    return [dict(zip(COLUMNS[table], r, strict=True)) for r in ds.rows[table]]


# ---------- reproducibility ----------


def test_same_seed_same_dataset(ds: Dataset) -> None:
    assert generate(SMALL).fingerprint() == ds.fingerprint()


def test_a_different_seed_gives_a_different_dataset(ds: Dataset) -> None:
    assert generate(replace(SMALL, seed=43)).fingerprint() != ds.fingerprint()


def test_reproducible_across_processes(ds: Dataset) -> None:
    """A fresh interpreter with a different string-hash seed: catches any dependence on set or hash ordering."""
    code = "from app.synthetic.config import SMALL; from app.synthetic.generator import generate; print(generate(SMALL).fingerprint())"
    for hash_seed in ("1", "12345"):
        out = subprocess.run(
            [sys.executable, "-c", code],
            cwd=BACKEND,
            env=os.environ | {"PYTHONHASHSEED": hash_seed},
            capture_output=True,
            text=True,
            check=True,
        )
        assert out.stdout.strip() == ds.fingerprint()


# ---------- consistency ----------


def test_volumes_scale_with_the_config(ds: Dataset) -> None:
    counts = ds.counts()
    assert counts["counterparties"] == SMALL.counterparties
    assert counts["cash_accounts"] == 7
    assert counts["money_market_deals"] > 100
    assert counts["cash_flows"] > 3_000
    assert counts["synthetic_labels"] > 0


def test_unique_keys(ds: Dataset) -> None:
    for table, column in (
        ("counterparties", "name"),
        ("money_market_deals", "deal_reference"),
        ("cash_flows", "transaction_reference"),
        ("liquid_assets", "security_id"),
        ("funding_sources", "name"),
    ):
        values = [r[column] for r in rows(ds, table)]
        assert len(values) == len(set(values)), f"{table}.{column}"
    pairs = [(r["counterparty_id"], r["effective_date"]) for r in rows(ds, "counterparty_rating_history")]
    assert len(pairs) == len(set(pairs))


def test_nothing_happens_after_the_reference_date(ds: Dataset) -> None:
    t0 = SMALL.reference_date
    assert all(r["actual_date"] is None or r["actual_date"] <= t0 for r in rows(ds, "cash_flows"))
    assert all(r["deal_date"] <= t0 for r in rows(ds, "money_market_deals"))
    assert all(r["rate_date"] <= t0 for r in rows(ds, "fx_rates"))
    assert all(r["effective_date"] <= t0 for r in rows(ds, "counterparty_rating_history"))


def test_flow_statuses_match_their_dates(ds: Dataset) -> None:
    t0 = SMALL.reference_date
    for r in rows(ds, "cash_flows"):
        if r["status"] is CashFlowStatus.SETTLED:
            assert r["actual_date"] is not None
            assert r["settled_amount"] is not None
        if r["status"] is CashFlowStatus.PROJECTED and r["expected_date"] > t0:
            continue  # the forward schedule
        if r["status"] is CashFlowStatus.PROJECTED:
            # Past due and unsettled: only late payers, so only flows with a counterparty (§5.4 overdue items).
            assert r["counterparty_id"] is not None
            assert r["category"] is CashFlowCategory.CUSTOMER


def test_future_customer_flows_are_not_generated(ds: Dataset) -> None:
    """Forecasting them is the ML task (§6.1); only contractual items are known ahead."""
    future = [r for r in rows(ds, "cash_flows") if r["expected_date"] > SMALL.reference_date]
    assert future
    assert {r["category"] for r in future} <= {
        CashFlowCategory.PRINCIPAL,
        CashFlowCategory.INTEREST,
        CashFlowCategory.PAYROLL,
        CashFlowCategory.TAX,
        CashFlowCategory.COUPON,
    }


def test_deals_carry_their_engine_schedule(ds: Dataset) -> None:
    flows: dict[object, list[dict[str, Any]]] = {}
    for r in rows(ds, "cash_flows"):
        if r["source"] is CashFlowSource.DEAL_SCHEDULE:
            flows.setdefault(r["deal_id"], []).append(r)
    t0 = SMALL.reference_date
    for d in rows(ds, "money_market_deals"):
        expected = build_schedule(
            ScheduleInput(
                direction=d["direction"],
                principal=d["principal"],
                interest_rate=d["interest_rate"],
                day_count=d["day_count"],
                value_date=d["value_date"],
                maturity_date=d["maturity_date"],
                interest_frequency=d["interest_frequency"],
                minor_units=minor_units(str(d["currency_code"])),
            )
        )
        got = flows[d["id"]]
        assert [(f["direction"], f["amount"], f["expected_date"]) for f in got] == [(f.direction, f.amount, f.date) for f in expected.flows]
        status = d["settlement_status"]
        if status is DealStatus.MATURED:
            assert d["maturity_date"] <= t0
        elif status is DealStatus.SETTLED:
            assert d["value_date"] <= t0 < d["maturity_date"]
        elif status is DealStatus.PENDING:
            assert d["value_date"] > t0


def test_cash_lands_exactly_on_target(ds: Dataset) -> None:
    """Cash(T0) = opening balance + settled flows after the opening date (§5.5)."""
    net: Counter[str] = Counter()
    for r in rows(ds, "cash_flows"):
        if r["status"] is CashFlowStatus.SETTLED:
            sign = 1 if r["direction"] is FlowDirection.IN else -1
            net[str(r["currency_code"])] += sign * r["settled_amount"]
    for account in rows(ds, "cash_accounts"):
        ccy = str(account["currency_code"])
        assert account["opening_balance"] + net[ccy] == Decimal(TARGET_CASH[ccy])


def test_anomaly_labels_point_at_real_flows(ds: Dataset) -> None:
    ids = {r["id"] for r in rows(ds, "cash_flows")}
    labels = rows(ds, "synthetic_labels")
    assert all(label["cash_flow_id"] is None or label["cash_flow_id"] in ids for label in labels)
    kinds = Counter(str(label["anomaly_type"]) for label in labels)
    assert set(kinds) == {"amount_spike", "duplicate_payment", "unusual_pair", "structuring", "drift", "outflow_surge"}
    daily = [label for label in labels if label["anomaly_type"] == "outflow_surge"]
    assert all(label["cash_flow_id"] is None for label in daily)  # a daily-level anomaly


def test_positions_respect_the_rules(ds: Dataset) -> None:
    for f in rows(ds, "funding_sources"):
        assert 0 <= f["utilized_amount"] <= f["available_amount"]
    for a in rows(ds, "liquid_assets"):
        assert 0 <= a["haircut"] < 1
        assert a["maturity_date"] > SMALL.reference_date
    assert all(e["currency_code"] != "USD" for e in rows(ds, "currency_exposures"))


def _isin_valid(code: str) -> bool:
    """The standard ISIN check: letters to numbers (A=10), then Luhn."""
    digits = "".join(str(int(c, 36)) for c in code[:-1])
    total = sum(
        (int(ch) * (2 if i % 2 == 0 else 1)) // 10 + (int(ch) * (2 if i % 2 == 0 else 1)) % 10 for i, ch in enumerate(reversed(digits))
    )
    return (10 - total % 10) % 10 == int(code[-1])


def test_isin_check_digits(ds: Dataset) -> None:
    assert _isin_valid("US0378331005")  # a published example: the check itself is right
    assert not _isin_valid("US0378331006")
    codes = [str(r["security_id"]) for r in rows(ds, "liquid_assets")] + [isin("XS", 7)]
    assert all(len(c) == 12 and _isin_valid(c) for c in codes)
