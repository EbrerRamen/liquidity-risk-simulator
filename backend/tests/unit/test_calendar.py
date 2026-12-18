"""Same cases as frontend/src/lib/calendar.test.ts."""

from datetime import date

import pytest

from app.core.calendar import add_months, following, is_business_day, modified_following, next_business_day, weekend_message


def test_business_days() -> None:
    assert is_business_day(date(2026, 11, 13))
    assert not is_business_day(date(2026, 11, 14))
    assert following(date(2026, 11, 14)) == date(2026, 11, 16)
    assert following(date(2026, 11, 13)) == date(2026, 11, 13)
    assert next_business_day(date(2026, 11, 13)) == date(2026, 11, 16)


def test_modified_following_stays_in_the_month() -> None:
    assert modified_following(date(2026, 11, 14)) == date(2026, 11, 16)
    assert modified_following(date(2026, 10, 31)) == date(2026, 10, 30)


@pytest.mark.parametrize(
    ("start", "months", "expected"),
    [
        (date(2026, 1, 15), 1, date(2026, 2, 15)),
        (date(2026, 1, 31), 1, date(2026, 2, 28)),
        (date(2026, 2, 28), 1, date(2026, 3, 31)),
        (date(2026, 3, 30), -1, date(2026, 2, 28)),
        (date(2026, 11, 30), 3, date(2027, 2, 28)),
        (date(2028, 1, 31), 1, date(2028, 2, 29)),
    ],
)
def test_add_months_end_of_month_rule(start: date, months: int, expected: date) -> None:
    assert add_months(start, months) == expected


def test_weekend_message() -> None:
    assert weekend_message(date(2026, 12, 13)) == "13 Dec 2026 is a Sunday; the next business day is 14 Dec 2026"
    assert weekend_message(date(2026, 12, 14)) is None
