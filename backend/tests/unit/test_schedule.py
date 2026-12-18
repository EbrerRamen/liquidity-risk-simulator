"""Golden tests for the deal schedule engine (M2.4 exit criterion). The same fixture checks the frontend's engine."""

import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.engines.schedule import ScheduleInput, build_schedule
from app.models.enums import DayCount, DealDirection, InterestFrequency

GOLDEN = json.loads((Path(__file__).parents[1] / "golden" / "schedules.json").read_text(encoding="utf-8"))["cases"]


def _input(raw: dict[str, Any]) -> ScheduleInput:
    return ScheduleInput(
        direction=DealDirection(raw["direction"]),
        principal=Decimal(raw["principal"]),
        interest_rate=Decimal(raw["interest_rate"]),
        day_count=DayCount(raw["day_count"]),
        value_date=date.fromisoformat(raw["value_date"]),
        maturity_date=date.fromisoformat(raw["maturity_date"]),
        interest_frequency=InterestFrequency(raw["interest_frequency"]),
        minor_units=raw["minor_units"],
    )


def _as_json(schedule: Any) -> dict[str, Any]:
    def d(x: date | None) -> str | None:
        return x.isoformat() if x else None

    return {
        "tenor_days": schedule.tenor_days,
        "periods": schedule.periods,
        "net_interest": str(schedule.net_interest),
        "flows": [
            {
                "kind": f.kind,
                "direction": f.direction.value,
                "amount": str(f.amount),
                "date": d(f.date),
                "unadjusted_date": d(f.unadjusted_date),
                "period": {"start": d(f.period.start), "end": d(f.period.end), "days": f.period.days} if f.period else None,
            }
            for f in schedule.flows
        ],
    }


@pytest.mark.parametrize("case", GOLDEN, ids=[c["name"] for c in GOLDEN])
def test_golden_schedules(case: dict[str, Any]) -> None:
    expected = case["expected"]
    for flow in expected["flows"]:
        flow.pop("working", None)
    assert _as_json(build_schedule(_input(case["input"]))) == expected


def test_principal_flows_net_to_zero_and_interest_sums_to_net() -> None:
    for case in GOLDEN:
        s = build_schedule(_input(case["input"]))
        principal = [f for f in s.flows if f.kind == "PRINCIPAL"]
        assert len(principal) == 2
        assert principal[0].amount == principal[1].amount
        assert principal[0].direction != principal[1].direction
        signed = sum((f.amount if f.direction.value == "IN" else -f.amount) for f in s.flows if f.kind == "INTEREST")
        assert signed == s.net_interest


@pytest.mark.parametrize(
    ("principal", "maturity"),
    [(Decimal(0), date(2027, 1, 1)), (Decimal(100), date(2026, 11, 16))],
    ids=["zero principal", "maturity on value date"],
)
def test_impossible_deals_are_refused(principal: Decimal, maturity: date) -> None:
    with pytest.raises(ValueError, match="must be"):
        build_schedule(
            ScheduleInput(
                DealDirection.LEND,
                principal,
                Decimal("0.05"),
                DayCount.ACT_360,
                date(2026, 11, 16),
                maturity,
                InterestFrequency.AT_MATURITY,
                2,
            )
        )
