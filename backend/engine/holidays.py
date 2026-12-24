"""Days on which the exchanges are closed, so that the last trading day of a week or month is known on that day.

Rules instead of a list, so that it never runs out. A closing nobody planned (a day of mourning) is only noticed the day
after. Milan is also closed on 15 August, but the funds' prices then still move in Frankfurt.
"""
from datetime import date, timedelta
from functools import lru_cache

import pandas as pd
from dateutil.easter import easter

MONDAY, THURSDAY = 0, 3


def _nth(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def _observed(day: date) -> date:
    """In the US a holiday on a Saturday is kept on Friday, one on a Sunday on Monday."""
    return day + timedelta(days={5: -1, 6: 1}.get(day.weekday(), 0))


@lru_cache(maxsize=64)
def new_york(year: int) -> frozenset[date]:
    first = date(year, 1, 1)
    days = {_nth(year, 1, MONDAY, 3), _nth(year, 2, MONDAY, 3), easter(year) - timedelta(days=2),
            _nth(year, 6, MONDAY, 1) - timedelta(days=7), _observed(date(year, 7, 4)), _nth(year, 9, MONDAY, 1), _nth(year, 11, THURSDAY, 4),
            _observed(date(year, 12, 25))}
    if first.weekday() != 5:                                   # on a Saturday it is not made up for
        days.add(_observed(first))
    if year >= 2022:
        days.add(_observed(date(year, 6, 19)))
    return frozenset(days)


@lru_cache(maxsize=64)
def frankfurt(year: int) -> frozenset[date]:
    sunday = easter(year)
    return frozenset({date(year, 1, 1), sunday - timedelta(days=2), sunday + timedelta(days=1), date(year, 5, 1),
                      date(year, 12, 24), date(year, 12, 25), date(year, 12, 26), date(year, 12, 31)})


def new_york_closes(day: pd.Timestamp) -> int:
    """The hour at which New York closes on a trading day: at one before some holidays."""
    after_thanksgiving = _nth(day.year, 11, THURSDAY, 4) + timedelta(days=1)
    return 13 if day.date() == after_thanksgiving or (day.month, day.day) in ((7, 3), (12, 24)) else 16


CALENDAR = {"funds": frankfurt, "commodities": frankfurt, "stocks": new_york}


def is_open(day: pd.Timestamp, market: str) -> bool:
    return day.weekday() < 5 and day.date() not in CALENDAR[market](day.year)


def next_open(day: pd.Timestamp, market: str) -> pd.Timestamp:
    """The first trading day after `day`."""
    day += pd.Timedelta(days=1)
    while not is_open(day, market):
        day += pd.Timedelta(days=1)
    return day
