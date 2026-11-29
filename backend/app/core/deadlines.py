"""Working-day arithmetic for Indian banks (Sundays, gazetted holidays, 2nd and 4th Saturdays are closed)."""
from __future__ import annotations

import datetime as dt

import holidays

_cache: dict[int, holidays.HolidayBase] = {}


def _holidays_for(year: int) -> holidays.HolidayBase:
    if year not in _cache:
        _cache[year] = holidays.India(years=year)
    return _cache[year]


def is_bank_day(d: dt.date) -> bool:
    if d.weekday() == 6:  # Sunday
        return False
    if d in _holidays_for(d.year):
        return False
    if d.weekday() == 5 and ((8 <= d.day <= 14) or (22 <= d.day <= 28)):  # 2nd and 4th Saturday
        return False
    return True


def add_days(start: dt.date, n: int, mode: str = "working") -> dt.date:
    """T + n days. `mode` is 'working' or 'calendar' (set by policy, so it can be corrected without code changes)."""
    if mode == "calendar":
        return start + dt.timedelta(days=n)
    d = start
    remaining = n
    while remaining > 0:
        d += dt.timedelta(days=1)
        if is_bank_day(d):
            remaining -= 1
    return d


def days_between(due: dt.date, as_of: dt.date, mode: str = "working") -> int:
    """How many days past `due` we are on `as_of` (0 if not late)."""
    if as_of <= due:
        return 0
    if mode == "calendar":
        return (as_of - due).days
    late, d = 0, due
    while d < as_of:
        d += dt.timedelta(days=1)
        if is_bank_day(d):
            late += 1
    return late


def end_of_day_utc(local_date: dt.date) -> dt.datetime:
    """23:59 IST on `local_date`, as naive UTC (the storage convention)."""
    ist_end = dt.datetime.combine(local_date, dt.time(23, 59))
    return ist_end - dt.timedelta(hours=5, minutes=30)
