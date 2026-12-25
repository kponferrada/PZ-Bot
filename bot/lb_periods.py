"""lb_periods.py: the days a leaderboard period covers (pure).

A port of BLib2's `BLib2/Periods.lua`, so Discord and the Chronicle say the same dates. Both run the same cases
(`tests/fixtures/leaderboard_periods.txt`, a copy of BLib2's). A day is 00:00 to 24:00 in Philippine time (UTC+8), a
week starts on Monday. A bad question raises ValueError; nothing is guessed.

A period here is a short text, so it fits into a button's custom id:
  today yesterday week lastWeek month lastMonth last7 last30 season all
  r<YYYYMMDD>-<YYYYMMDD>    picked dates, both included
  w<YYYY>-W<nn>             a closed week of the Reputation ranking

The first version of these sums and their edge cases: the bot's branch rescue/leaderboards-2026-11-30.
"""

from __future__ import annotations

import datetime
import re
from dataclasses import dataclass
from typing import Optional

TZ = datetime.timezone(datetime.timedelta(hours=8))  # Philippine time, as BLib2.Periods.OFFSET
MAX_DAYS = 366
_DAY = datetime.timedelta(days=1)

# id -> (menu label, BLib2's period, its days)
NAMED = {
    "today": ("Today", "today", None),
    "yesterday": ("Yesterday", "yesterday", None),
    "week": ("This week", "week", None),
    "lastWeek": ("Last week", "lastWeek", None),
    "month": ("This month", "month", None),
    "lastMonth": ("Last month", "lastMonth", None),
    "last7": ("Last 7 days", "last", 7),
    "last30": ("Last 30 days", "last", 30),
    "season": ("This season", "season", None),
    "all": ("All time", "all", None),
}
_RANGE_RE = re.compile(r"^r(\d{8})-(\d{8})$")
_WEEK_RE = re.compile(r"^w(\d{4})-W(\d{2})$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$", re.ASCII)


@dataclass(frozen=True)
class Period:
    id: str
    kind: str                         # "days" | "season" | "all"
    first: Optional[datetime.date]    # days: both included
    last: Optional[datetime.date]
    today: datetime.date
    closed: bool                      # the last day is over: the figures no longer grow

    @property
    def days(self) -> int:
        return (self.last - self.first).days + 1 if self.first else 0


def now_local(now=None) -> datetime.datetime:
    """`now` (None, epoch seconds or an aware datetime) in Philippine time."""
    if now is None:
        return datetime.datetime.now(TZ)
    if isinstance(now, (int, float)):
        return datetime.datetime.fromtimestamp(now, TZ)
    return now.astimezone(TZ)


def date_of(text) -> datetime.date:
    if not isinstance(text, str) or not _DATE_RE.match(text):
        raise ValueError("a date is YYYY-MM-DD")
    try:
        return datetime.date.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{text} is not a real date") from None


def monday_of(day: datetime.date) -> datetime.date:
    return day - datetime.timedelta(days=day.weekday())


def week_id(day: datetime.date) -> str:
    """The ISO week of a day, as BT2 and BLib2 write it: 2026-W52."""
    year, week, _ = day.isocalendar()
    return f"{year}-W{week:02d}"


def week_days(week: str) -> tuple[datetime.date, datetime.date]:
    m = _WEEK_RE.match("w" + (week or ""))
    if not m:
        raise ValueError(f"{week} is not a week")
    try:
        monday = datetime.date.fromisocalendar(int(m[1]), int(m[2]), 1)
    except ValueError:
        raise ValueError(f"{week} is not a week") from None
    return monday, monday + 6 * _DAY


def resolve_query(period, days=None, first=None, last=None, now=None) -> tuple:
    """BLib2.Periods.range: -> (kind, first day, last day, today, closed)."""
    names = {v[1] for v in NAMED.values()} | {"range"}
    if period not in names:
        raise ValueError("unknown period")
    if period != "last" and days is not None:
        raise ValueError("days goes with the period last")
    if period != "range" and (first is not None or last is not None):
        raise ValueError("from and to go with the period range")
    today = now_local(now).date()
    if period in ("season", "all"):
        return period, None, None, today, False
    a = b = today
    if period == "yesterday":
        a = b = today - _DAY
    elif period == "week":
        a = monday_of(today)
    elif period == "lastWeek":
        b = monday_of(today) - _DAY
        a = b - 6 * _DAY
    elif period == "month":
        a = today.replace(day=1)
    elif period == "lastMonth":
        b = today.replace(day=1) - _DAY
        a = b.replace(day=1)
    elif period == "last":
        if isinstance(days, bool) or not isinstance(days, (int, float)) or days != int(days) \
                or not 1 <= days <= MAX_DAYS:
            raise ValueError("days must be a whole number from 1 to 366")
        a = today - (int(days) - 1) * _DAY
    elif period == "range":
        a, b = date_of(first), date_of(last)
        if a > b:
            raise ValueError("The first date is after the last one.")
        if b > today:
            raise ValueError("The last date is after today.")
        if (b - a).days + 1 > MAX_DAYS:
            raise ValueError("Pick at most 366 days.")
    return "days", a, b, today, b < today


def resolve(pid: str, now=None) -> Period:
    """The days of a period id. ValueError for one that is not known (or a range that ends after today)."""
    if pid in NAMED:
        _, name, days = NAMED[pid]
        return Period(pid, *resolve_query(name, days, now=now))
    m = _RANGE_RE.match(pid or "")
    if m:
        a, b = (f"{t[:4]}-{t[4:6]}-{t[6:]}" for t in m.groups())
        return Period(pid, *resolve_query("range", first=a, last=b, now=now))
    if _WEEK_RE.match(pid or ""):
        a, b = week_days(pid[1:])
        today = now_local(now).date()
        if b >= today:
            raise ValueError("That week is not over yet.")
        return Period(pid, "days", a, b, today, True)
    raise ValueError("unknown period")


def closed_week(period: Period) -> Optional[str]:
    """The week id when the period is one whole closed week picked as a week, else None."""
    if period.id == "lastWeek" or _WEEK_RE.match(period.id):
        return week_id(period.first)
    return None


def range_id(first: datetime.date, last: datetime.date) -> str:
    return f"r{first:%Y%m%d}-{last:%Y%m%d}"


_LOOSE_DATE = re.compile(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})")


def parse_range(text: str, now=None) -> str:
    """'2026-12-01 to 2026-12-10' (or one date) as a period id. ValueError with a text for the player."""
    found = _LOOSE_DATE.findall(text or "")
    if len(found) not in (1, 2):
        raise ValueError("Write the dates as 2026-12-01 to 2026-12-10.")
    try:
        dates = [datetime.date(int(y), int(m), int(d)) for y, m, d in found]
    except ValueError:
        raise ValueError("One of those is not a real date.") from None
    pid = range_id(dates[0], dates[-1])
    resolve(pid, now)
    return pid


# ---- texts ------------------------------------------------------------------

def dates_text(a: datetime.date, b: datetime.date) -> str:
    """'1 to 25 Dec 2026', '28 Dec 2026 to 1 Jan 2027', '25 Dec 2026'."""
    end = f"{b.day} {b:%b %Y}"
    if a == b:
        return end
    if a.year != b.year:
        return f"{a.day} {a:%b %Y} to {end}"
    if a.month != b.month:
        return f"{a.day} {a:%b} to {end}"
    return f"{a.day} to {end}"


def label(pid: str) -> str:
    if pid in NAMED:
        return NAMED[pid][0]
    m = _WEEK_RE.match(pid or "")
    if m:
        return f"Week {int(m[2])}"
    m = _RANGE_RE.match(pid or "")
    if m:
        a, b = (datetime.date(int(t[:4]), int(t[4:6]), int(t[6:])) for t in m.groups())
        return dates_text(a, b)
    return pid


def title(period: Period) -> str:
    """'This month: 1 to 25 Dec 2026'; season and all time have no dates."""
    if period.kind != "days":
        return label(period.id)
    dates = dates_text(period.first, period.last)
    return dates if period.id.startswith("r") else f"{label(period.id)}: {dates}"
