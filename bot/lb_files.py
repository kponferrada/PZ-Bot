"""lb_files.py: read the leaderboard files BLib2 writes, and copy them into the bot's database.

The format is BLib2's `docs/leaderboards/DAY-FILES.md` (format 1); `tests/fixtures/leaderboards/` holds its sample files.
`index.json` names every file that counts, with its revision, size and checksum. A file is taken when its revision is
new; one that does not match the index was caught half-written and is tried again at the next round.

`plan` looks at an index and says what to fetch, or why to stop:
  - a restored backup (the sequence or a revision went back, or another set of files) or a new season: nothing is
    copied until staff says so (`accept`, /leaderboardsync, /seasonreset)
  - another format: nothing is read

Everything here is plain work on bytes and the store; `lb_sync` does the SFTP and Discord side.
"""

from __future__ import annotations

import json
import re
import zlib
from dataclasses import dataclass, field

import lb_periods as periods
from lb_store import FACTION_PREFIX, Store

FORMAT = 1
FOLDER = "BLib2/mods/blib2/leaderboards"        # in Lua/ or the owner's mod_storage folder (game_files.OWNERS)
INDEX = f"{FOLDER}/index.json"

_DAY_FILE = re.compile(r"^day-(\d{4}-\d{2}-\d{2})\.json$", re.ASCII)
_FIXED = ("players.json", "totals.json", "weeks.json", "lives.json")
MAX_BYTES = 32 * 1024 * 1024                    # nothing BLib2 writes comes near; a wrong size is not fetched


class BadFile(Exception):
    """Not a whole file of the format: keep what is there and try again."""


class OtherFormat(Exception):
    """A format this bot does not know."""


@dataclass
class Plan:
    index: dict
    fetch: list = field(default_factory=list)   # file names, in the order to take them
    stop: str = ""                              # "season" | "backup": copy nothing, tell staff


def _object(data: bytes, kind: str) -> dict:
    try:
        doc = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError) as e:
        raise BadFile(f"{kind}: not whole JSON ({e})") from None
    if not isinstance(doc, dict):
        raise BadFile(f"{kind}: not an object")
    if doc.get("format") != FORMAT:
        raise OtherFormat(f"format {doc.get('format')!r}")
    if doc.get("kind") != kind or not isinstance(doc.get("season"), str) or not doc["season"]:
        raise BadFile(f"{kind}: wrong kind or no season")
    return doc


def _number(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value < 1e15:
        raise BadFile(f"not a figure: {value!r}")
    return value


def _part(doc: dict, name: str, kind=dict):
    value = doc.get(name)
    if not isinstance(value, kind):
        raise BadFile(f"{name} is missing")
    return value


def _order(name: str) -> tuple:
    # names first, so no figure is ever without its player; then the newest days
    return (_FIXED.index(name), "") if name in _FIXED else (len(_FIXED), [-ord(c) for c in name])


def read_index(data: bytes) -> dict:
    doc = _object(data, "index")
    files = {}
    for name, entry in _part(doc, "files").items():
        if name not in _FIXED and not _DAY_FILE.match(name):
            continue                            # a kind of file this bot does not know (never used as a path)
        if not isinstance(entry, dict) or not isinstance(entry.get("checksum"), str):
            raise BadFile(f"index: {name}")
        files[name] = {"revision": int(_number(entry.get("revision"))), "size": int(_number(entry.get("size"))),
                       "checksum": entry["checksum"].lower(), "asOf": _number(entry.get("asOf", 0))}
    return {"season": doc["season"], "sequence": int(_number(doc.get("sequence"))),
            "startedAt": int(_number(doc.get("startedAt"))), "writtenAt": _number(doc.get("writtenAt")),
            "firstDay": doc.get("firstDay"), "files": files}


def plan(store: Store, data: bytes) -> Plan:
    """What to do with this index. Raises BadFile or OtherFormat."""
    index = read_index(data)
    season, last = store.get("season"), store.get("sync") or {}
    if season is not None and season != index["season"]:
        if not store.get("expect_season"):
            return Plan(index, stop="season")
        accept(store, index)
        season, last = index["season"], {}
    known = store.files()
    if season is not None and last and (index["sequence"] < last["sequence"] or index["startedAt"] != last["startedAt"]):
        return Plan(index, stop="backup")
    fetch = []
    for name, entry in index["files"].items():
        have = known.get(name)
        if have is None or have[0] != index["season"]:
            fetch.append(name)
        elif entry["revision"] < have[1]:
            return Plan(index, stop="backup")
        elif entry["revision"] > have[1]:
            fetch.append(name)
    if season is None:
        accept(store, index)
    return Plan(index, sorted(fetch, key=_order))


def accept(store: Store, index: dict) -> None:
    """Copy from this set of files from now on: the first one, a new season, or a restored backup staff agreed to.
    Older seasons stay. The days the new files cover are copied again."""
    with store.write():
        if store.get("season") == index["season"] and index["firstDay"]:
            store.drop_days(index["season"], periods.date_of(index["firstDay"]))
        store.season_number(index["season"])
        store.set("season", index["season"])
        store.set("sync", None)
        store.set("expect_season", None)
        store.set("stopped", None)
        store.forget_files()


def finish(store: Store, index: dict, whole: bool) -> None:
    """The end of a round: what the next index is compared with. `whole`: every file of this index is in."""
    with store.write():
        store.set("sync", {"sequence": index["sequence"], "startedAt": index["startedAt"]})
        if whole:
            store.set("written", index["writtenAt"] / 1000)
        totals = index["files"].get("totals.json")
        if totals and store.files().get("totals.json") == (index["season"], totals["revision"]):
            store.set("deaths_at", totals["asOf"] / 1000)


def copy(store: Store, index: dict, name: str, data: bytes) -> None:
    """Check one file against the index and put it in, in one transaction. Raises BadFile / OtherFormat."""
    entry = index["files"][name]
    if len(data) != entry["size"] or f"{zlib.adler32(data):08x}" != entry["checksum"]:
        raise BadFile(f"{name}: not the size or checksum of the index")
    day = _DAY_FILE.match(name)
    kind = "day" if day else name[:-len(".json")]
    doc = _object(data, kind)
    if doc["season"] != index["season"]:
        raise BadFile(f"{name}: of another season")
    try:
        with store.write():
            if day:
                if doc.get("day") != day[1]:
                    raise BadFile(f"{name}: holds {doc.get('day')!r}")
                store.put_day(doc["season"], periods.date_of(day[1]), _day_rows(doc))
            else:
                _COPY[kind](store, doc, index)
            store.set_file(name, doc["season"], entry["revision"])
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        raise BadFile(f"{name}: {type(e).__name__}: {e}") from None


def _columns(doc: dict, name: str) -> list:
    columns = _part(doc, name, list)
    if not all(isinstance(c, str) and c for c in columns) or len(set(columns)) != len(columns):
        raise BadFile(f"{name}: bad columns")
    return columns


def _line(key: str, columns: list, values):
    if not isinstance(values, list) or len(values) != len(columns):
        raise BadFile("a line does not fit its columns")
    for stat, value in zip(columns, values):
        yield key, stat, _number(value)


def _day_rows(doc: dict) -> list:
    rows = []
    for names, people in (("playerStats", "players"), ("factionStats", "factions")):
        columns = _columns(doc, names)
        for key, values in _part(doc, people).items():
            rows += _line(key, columns, values)
    return rows


def _text(value):
    return value if isinstance(value, str) and value.strip() else None


def _weapon(value) -> tuple:
    """(name or the last part of the item's id, kills)"""
    if not isinstance(value, dict):
        return None, None
    item = _text(value.get("item"))
    name = _text(value.get("name")) or (item.rsplit(".", 1)[-1] if item else None)
    return name, int(_number(value.get("kills", 0)))


def _copy_totals(store: Store, doc: dict, index: dict) -> None:
    season, every = [], []
    for names, people in (("playerStats", "players"), ("factionStats", "factions")):
        columns = _columns(doc, names)
        for key, both in _part(doc, people).items():
            season += _line(key, columns, both["season"])
            every += _line(key, columns, both.get("all", both["season"]))
    firsts, open_season, open_all = {}, [], []
    for stat in _part(doc, "stats", list):
        if stat.get("firstDay"):
            firsts[stat["id"]] = periods.date_of(stat["firstDay"])
        if stat.get("seasonComplete") is False:
            open_season.append(stat["id"])
        if stat.get("allComplete") is False:
            open_all.append(stat["id"])
    store.put_totals(doc["season"], season, every)
    store.put_firsts(doc["season"], periods.date_of(index["firstDay"]) if index["firstDay"] else None, firsts)
    store.set("not_whole", {"season": open_season, "all": open_all})


def _copy_players(store: Store, doc: dict, _index: dict) -> None:
    rows = []
    for key, p in _part(doc, "players").items():
        weapon, kills = _weapon(p.get("weapon"))
        rows.append({"key": key, "login": _text(p.get("login")), "name": _text(p.get("name")),
                     "faction": _text(p.get("faction")), "weapon": weapon, "weapon_kills": kills})
    store.put_people(rows, {k: _text(f.get("name")) for k, f in _part(doc, "factions").items()
                            if k.startswith(FACTION_PREFIX)})


def _copy_weeks(store: Store, doc: dict, _index: dict) -> None:
    rows = []
    for board, b in _part(doc, "boards").items():
        for week, w in b["weeks"].items():
            periods.week_days(week)
            for r in w["rows"]:
                rows.append((board, week, int(_number(r["place"])), r["key"], _number(r["value"]),
                             _text(r.get("name")), _text(r.get("title"))))
    store.put_weeks(doc["season"], rows)


def _copy_lives(store: Store, doc: dict, _index: dict) -> None:
    rows = []
    for key, lives in _part(doc, "players").items():
        for n, life in enumerate(lives):
            weapon, kills = _weapon(life.get("weapon"))
            died = life.get("died")
            rows.append((key, n, _text(life.get("name")), int(_number(died) / 1000) if died is not None else None,
                         _number(life.get("days", 0)), int(_number(life.get("kills", 0))), weapon, kills))
    store.put_lives(doc["season"], rows)


_COPY = {"totals": _copy_totals, "players": _copy_players, "weeks": _copy_weeks, "lives": _copy_lives}
