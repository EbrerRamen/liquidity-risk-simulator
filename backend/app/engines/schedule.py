"""Deal cash-flow schedules (TECHNICAL_PLAN §5.3).

- LEND: principal OUT on the value date, interest IN on each payment date,
  principal IN at maturity. BORROW is the mirror image.
- Interest for period k: I = P x r x d / B, with d the actual days in
  [start, end) and B = 360 (ACT/360) or 365 (ACT/365F). Rounded once,
  half-even, to the currency's minor units.
- Periodic payment dates roll from the value date by 1, 3 or 6 months (end-of-
  month rule), adjusted by Modified Following. The last period ends at maturity.
- A negative interest amount reverses the flow's direction.

Mirrors frontend/src/mocks/schedule.ts; both are checked against tests/golden/schedules.json.
"""

import datetime as dt
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from typing import Literal

from app.core.calendar import add_months, modified_following
from app.models.enums import DayCount, DealDirection, FlowDirection, InterestFrequency

_MONTHS = {InterestFrequency.AT_MATURITY: 0, InterestFrequency.MONTHLY: 1, InterestFrequency.QUARTERLY: 3, InterestFrequency.SEMI_ANNUAL: 6}
_BASIS = {DayCount.ACT_360: 360, DayCount.ACT_365F: 365}


@dataclass(frozen=True)
class ScheduleInput:
    direction: DealDirection
    principal: Decimal  # > 0, in the deal currency
    interest_rate: Decimal  # annual fraction: 0.0525 = 5.25%; negative allowed
    day_count: DayCount
    value_date: date
    maturity_date: date
    interest_frequency: InterestFrequency
    minor_units: int  # the currency's decimal places: 2, or 0 for JPY


@dataclass(frozen=True)
class Period:
    start: date
    end: date
    days: int


@dataclass(frozen=True)
class ScheduleFlow:
    kind: Literal["PRINCIPAL", "INTEREST"]
    direction: FlowDirection
    amount: Decimal  # positive
    date: dt.date  # the adjusted payment date
    unadjusted_date: dt.date | None  # set when Modified Following moved the date
    period: Period | None


@dataclass(frozen=True)
class Schedule:
    flows: tuple[ScheduleFlow, ...]
    tenor_days: int
    #: Net interest from the deal holder's side: positive = received.
    net_interest: Decimal
    periods: int


def _payment_dates(value: date, maturity: date, frequency: InterestFrequency) -> list[tuple[date, date | None]]:
    step = _MONTHS[frequency]
    ends: list[tuple[date, date | None]] = []
    if step:
        k = 1
        while (raw := add_months(value, k * step)) < maturity:
            adjusted = modified_following(raw)
            if adjusted >= maturity:
                break
            ends.append((adjusted, raw if adjusted != raw else None))
            k += 1
    ends.append((maturity, None))
    return ends


def build_schedule(deal: ScheduleInput) -> Schedule:
    if deal.principal <= 0:
        raise ValueError("principal must be positive")
    if deal.maturity_date <= deal.value_date:
        raise ValueError("maturity must be after the value date")

    quantum = Decimal(1).scaleb(-deal.minor_units)
    principal = deal.principal.quantize(quantum, rounding=ROUND_HALF_EVEN)
    lend = deal.direction is DealDirection.LEND
    basis = _BASIS[deal.day_count]

    flows = [ScheduleFlow("PRINCIPAL", FlowDirection.OUT if lend else FlowDirection.IN, principal, deal.value_date, None, None)]
    net = Decimal(0)
    start = deal.value_date
    for end, unadjusted in _payment_dates(deal.value_date, deal.maturity_date, deal.interest_frequency):
        days = (end - start).days
        # Exact until the single rounding step: plenty of precision for 16-digit principals and 8-digit rates.
        with localcontext(prec=60):
            interest = (principal * deal.interest_rate * days / basis).quantize(quantum, rounding=ROUND_HALF_EVEN)
        if interest != 0:
            # Positive interest goes to the lender; a negative rate reverses that.
            receive = (interest > 0) == lend
            flows.append(
                ScheduleFlow(
                    "INTEREST", FlowDirection.IN if receive else FlowDirection.OUT, abs(interest), end, unadjusted, Period(start, end, days)
                )
            )
            net += abs(interest) if receive else -abs(interest)
        start = end
    flows.append(ScheduleFlow("PRINCIPAL", FlowDirection.IN if lend else FlowDirection.OUT, principal, deal.maturity_date, None, None))

    return Schedule(
        flows=tuple(flows),
        tenor_days=(deal.maturity_date - deal.value_date).days,
        net_interest=net.quantize(quantum),
        periods=len(_payment_dates(deal.value_date, deal.maturity_date, deal.interest_frequency)),
    )
