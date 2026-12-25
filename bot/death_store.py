"""death_store.py — record death events with timestamps for day/week counts and the death number.

The death card's "DEATH COUNT" panel shows TODAY / THIS WEEK counts plus a big
total number. The total comes from the copied leaderboard files (`lb_sync`) plus
the deaths logged here after those files' time (`number_death`). This module keeps
a local timestamped log of deaths so the bot can also answer "how many times did
THIS survivor die today / this week" — keyed on the login name.

The log is a small JSON file (deaths.json) with one event per death:
    {"survivor": "foo", "ts": 1726600000.0, "game_dt": "1993-7-22 14:32", "at": 1726599999, "no": 12}

`ts` is the bot's clock, `at` the game server's (the log file's own time; the
leaderboard files are stamped with the same clock), `no` the number it was posted with.

Day/week boundaries use Philippine time (UTC+8), matching the community.
"""

from __future__ import annotations

import datetime
import json
import time
from pathlib import Path

_STORE_PATH = Path(__file__).parent / "deaths.json"
_TZ = datetime.timezone(datetime.timedelta(hours=8))  # GMT+8 (Philippines)


def _load() -> list:
    try:
        data = json.loads(_STORE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if isinstance(data, dict):
        return data.get("events", [])
    return data


def _save(events: list) -> None:
    try:
        _STORE_PATH.write_text(json.dumps({"events": events}), encoding="utf-8")
    except OSError as e:
        print(f"[DeathStore] failed to write deaths.json: {e}")


def record_death(survivor: str, game_date_time: str = "", at: float | None = None) -> bool:
    """Append a death event (timestamped now). False: this death is already in the log.

    Deduplicated on (survivor, game_date_time): if the Death Log file is
    re-read after a server restart, the same block must not double-count.
    `at` is the death's time by the game server's clock.
    """
    events = _load()
    if game_date_time:
        for e in events:
            if e.get("survivor") == survivor and e.get("game_dt") == game_date_time:
                return False
    now = time.time()
    events.append({
        "survivor": survivor,
        "ts": now,
        "game_dt": game_date_time,
        "at": at or now,
    })
    _save(events)
    return True


def number_death(survivor: str, in_files: int = 0, files_at: float = 0) -> int:
    """The number of the death just recorded for `survivor`, kept with it.

    `in_files` deaths are in the leaderboard files, which hold every death up to
    `files_at`; the ones logged here after that time come on top. A number that was
    posted before is never given again.
    """
    events = _load()
    mine = [e for e in events if e.get("survivor") == survivor]
    after = sum(1 for e in mine if (e.get("at") or e.get("ts") or 0) > files_at)
    posted = max((e.get("no") or 0 for e in mine), default=0)
    number = max(in_files + after, posted + 1)
    if mine:
        mine[-1]["no"] = number
        _save(events)
    return number


def _day_start(ts: float) -> float:
    dt = datetime.datetime.fromtimestamp(ts, tz=_TZ)
    return dt.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def _week_start(ts: float) -> float:
    dt = datetime.datetime.fromtimestamp(ts, tz=_TZ)
    monday = dt - datetime.timedelta(days=dt.weekday())
    return monday.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def count_since(ts: float, survivor: str = "") -> int:
    """Deaths with a timestamp >= `ts`.

    When `survivor` is given, only that survivor's deaths are counted — the
    death card shows per-character day/week counts, not the whole server's.
    """
    events = _load()
    if survivor:
        return sum(
            1 for e in events
            if e.get("survivor") == survivor and e.get("ts", 0) >= ts
        )
    return sum(1 for e in events if e.get("ts", 0) >= ts)


def count_today(survivor: str = "") -> int:
    return count_since(_day_start(time.time()), survivor)


def count_week(survivor: str = "") -> int:
    return count_since(_week_start(time.time()), survivor)


def count_all() -> int:
    """Total deaths in the local log (the registry number; not a player's total)."""
    return len(_load())
