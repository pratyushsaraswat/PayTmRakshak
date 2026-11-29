"""Single source of 'now'.

All timestamps are stored as naive UTC. A *demo clock offset* lets the team fast-forward days during a
demonstration (for example, to show a refund deadline passing). The UI must show a visible
"demo clock" badge whenever the offset is non-zero.
"""
from __future__ import annotations

import datetime as dt

_IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
_offset = dt.timedelta(0)


def now_utc() -> dt.datetime:
    return (dt.datetime.now(dt.timezone.utc) + _offset).replace(tzinfo=None)


def to_ist(naive_utc: dt.datetime) -> dt.datetime:
    return naive_utc.replace(tzinfo=dt.timezone.utc).astimezone(_IST).replace(tzinfo=None)


def today_ist() -> dt.date:
    return to_ist(now_utc()).date()


def advance(days: int = 0, hours: int = 0) -> dt.timedelta:
    global _offset
    _offset += dt.timedelta(days=days, hours=hours)
    return _offset


def reset() -> None:
    global _offset
    _offset = dt.timedelta(0)


def offset() -> dt.timedelta:
    return _offset
