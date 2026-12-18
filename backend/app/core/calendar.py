"""Business-day calendar (TECHNICAL_PLAN §5.2): weekends only, no holiday calendars in v1.

Mirrors frontend/src/lib/calendar.ts; both are checked against tests/golden/schedules.json.
"""

import calendar
from datetime import date, timedelta


def is_business_day(d: date) -> bool:
    return d.isoweekday() <= 5


def following(d: date) -> date:
    """The next business day on or after `d`."""
    while not is_business_day(d):
        d += timedelta(days=1)
    return d


def preceding(d: date) -> date:
    while not is_business_day(d):
        d -= timedelta(days=1)
    return d


def modified_following(d: date) -> date:
    """Following, unless that crosses into the next month; then the business day before."""
    f = following(d)
    return f if f.month == d.month else preceding(d)


def next_business_day(d: date) -> date:
    return following(d + timedelta(days=1))


def add_months(d: date, n: int) -> date:
    """Add months with the end-of-month rule: a month-end start rolls to month-ends."""
    last = calendar.monthrange(d.year, d.month)[1]
    total = d.year * 12 + (d.month - 1) + n
    year, month = divmod(total, 12)
    month += 1
    target_last = calendar.monthrange(year, month)[1]
    day = target_last if d.day == last else min(d.day, target_last)
    return date(year, month, day)


def weekend_message(d: date) -> str | None:
    """ "13 Dec 2026 is a Sunday; the next business day is 14 Dec 2026", or None for a business day."""
    if is_business_day(d):
        return None
    return f"{d:%d %b %Y} is a {d:%A}; the next business day is {following(d):%d %b %Y}"
