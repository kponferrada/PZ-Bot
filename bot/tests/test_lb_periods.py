"""The days of a leaderboard period: BLib2's own cases, and the texts and ids the bot adds.

Run from bot/:  python -m pytest tests
"""

import datetime
import os
import subprocess
import sys
from pathlib import Path

import pytest

BOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BOT))

import lb_periods as P  # noqa: E402

CASES = Path(__file__).parent / "fixtures" / "leaderboard_periods.txt"
NOW = datetime.datetime(2026, 12, 25, 4, 0, tzinfo=datetime.timezone.utc)


@pytest.mark.parametrize("line", [l for l in CASES.read_text(encoding="utf-8").splitlines()
                                  if l and not l.startswith("#")])
def test_the_same_days_as_blib2(line):
    # now|period|days|from|to|first|last|closed, or ...|ERR (from and to may be empty, so split by position)
    f = line.split("|")
    now = datetime.datetime.fromisoformat(f[0].replace("Z", "+00:00"))
    days = float(f[2]) if f[2] else None
    first, last = f[3] or None, f[4] or None
    if f[-1] == "ERR":
        with pytest.raises(ValueError):
            P.resolve_query(f[1], days, first, last, now)
        return
    kind, a, b, _today, closed = P.resolve_query(f[1], days, first, last, now)
    assert (kind, a.isoformat(), b.isoformat(), "yes" if closed else "no") == ("days", *f[-3:])


def test_the_cases_are_blib2s_own():
    """The copy is the same as BLib2's file, when the workspace (or BLIB2_DIR) has it."""
    roots = [Path(os.environ["BLIB2_DIR"])] if os.environ.get("BLIB2_DIR") else []
    git = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=BOT,
                         capture_output=True, text=True).stdout.strip()
    for up in [*BOT.parents, *(Path(git).parents if git else ())]:
        roots.append(up / "01-FRAMEWORKS/Barangay/blib-v2")
    for root in roots:
        theirs = root / "tests/fixtures/leaderboard_periods.txt"
        if theirs.is_file():
            assert theirs.read_text(encoding="utf-8") == CASES.read_text(encoding="utf-8")
            return
    pytest.skip("BLib2 is not beside this repo")


def test_named_periods_and_ids():
    assert P.resolve("last7", NOW).first == datetime.date(2026, 12, 19)
    assert P.resolve("last30", NOW).days == 30
    assert P.resolve("season", NOW).kind == "season" and P.resolve("all", NOW).first is None
    p = P.resolve("r20261201-20261210", NOW)
    assert (p.days, p.closed) == (10, True)
    w = P.resolve("w2026-W51", NOW)
    assert (w.first.isoformat(), w.last.isoformat(), w.closed) == ("2026-12-14", "2026-12-20", True)
    assert P.closed_week(w) == "2026-W51" == P.closed_week(P.resolve("lastWeek", NOW))
    assert P.closed_week(P.resolve("week", NOW)) is None
    for bad in ("", "fortnight", "r20261201-20261232", "w2026-W52", "w2026-W60", "r20261226-20261227", None):
        with pytest.raises(ValueError):
            P.resolve(bad, NOW)


def test_week_ids_over_new_year():
    assert P.week_id(datetime.date(2027, 1, 1)) == "2026-W53"
    assert P.week_id(datetime.date(2027, 1, 4)) == "2027-W01"
    assert P.week_days("2026-W53") == (datetime.date(2026, 12, 28), datetime.date(2027, 1, 3))


def test_texts():
    d = datetime.date
    assert P.dates_text(d(2026, 12, 1), d(2026, 12, 25)) == "1 to 25 Dec 2026"
    assert P.dates_text(d(2026, 11, 30), d(2026, 12, 6)) == "30 Nov to 6 Dec 2026"
    assert P.dates_text(d(2026, 12, 28), d(2027, 1, 1)) == "28 Dec 2026 to 1 Jan 2027"
    assert P.dates_text(d(2026, 12, 25), d(2026, 12, 25)) == "25 Dec 2026"
    assert P.title(P.resolve("month", NOW)) == "This month: 1 to 25 Dec 2026"
    assert P.title(P.resolve("all", NOW)) == "All time"
    assert P.title(P.resolve("r20261201-20261210", NOW)) == "1 to 10 Dec 2026"
    assert P.title(P.resolve("w2026-W51", NOW)) == "Week 51: 14 to 20 Dec 2026"


def test_dates_as_a_player_types_them():
    assert P.parse_range("2026-12-01 to 2026-12-10", NOW) == "r20261201-20261210"
    assert P.parse_range("2026/12/1 - 2026.12.10", NOW) == "r20261201-20261210"
    assert P.parse_range("2026-12-01", NOW) == "r20261201-20261201"
    for bad in ("", "last week", "2026-02-30", "2026-12-10 to 2026-12-01", "2026-12-20 to 2026-12-27",
                "2025-01-01 to 2026-12-01"):
        with pytest.raises(ValueError):
            P.parse_range(bad, NOW)
