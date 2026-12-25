"""bt_progression.py — read the Barangay Tales progression export.

Barangay Tales v2 (server mod, BT2 on BLib2) writes its full progression
state as JSON (`JsonExport.lua`), refreshed at most every 5 minutes and at
least every 10, through BLib2.Files (scope "server"):
`Lua/BLib2/mods/barangaytales2/progression.json`. Barangay Tales v1's paths
are not read (user, 2026-10-25). This module reads the export over SFTP,
caches it briefly, and shapes the parts the bot shows.

Weekly Survivor Ranking (BT `WeeklyRanking.lua`):
  - Weekly Reputation Points (RP) from wealth, zombie kills, quests and event
    wins; the week runs Monday 00:00 -> Sunday 23:59:59 in GMT+8.
  - When a week ends, places 1-5 get a weekly title for the following week,
    and so do the top 5 factions by weekly Faction Reputation (members wear
    it; BT `FactionWeekly.lua`).
  - `weeklyRanking` in the export holds `weekId`, `leaderboard` (every active
    player, ranked), `top5`, and `history` ({weekId: {top5, factionTop5,
    finalizedAt}}, where each finalized row carries the `title` granted).
  - A player's `titles` list holds `weekly:<title>` while their weekly title
    lasts and `fweekly:<title>` while their faction holds one. The id keeps the
    configured name even when the holder renames it.
  - The current faction standings are each faction's `weeklyRep`.

The export has no rank -> title table, so titles come from
`DEFAULT_WEEKLY_TITLES` / `DEFAULT_FACTION_TITLES`, copies of BT's
`Config.WeeklyRanking.titles` / `.factionTitles`. If a future export adds
`weeklyRanking.titles` / `.factionTitles` ([{rank, title}]), that wins.

Fire ranks (rank sync, leaderboard badges) follow BT's `Notebook.fireTier`:
the current weekly title holders (last finalized week's top 5 who still hold
the title) are Inferno..Spark for places 1..5; anyone else with RP this week
is Fuel.

Config (see config.env.example):
  BT_PROGRESSION_PATH — full SFTP path to the export. Default: the BLib path,
                        falling back to the pre-0.83 path until the BLib one
                        has been read once.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Optional

import game_files
import sftp_client

# Copy of Barangay Tales Config.WeeklyRanking.titles / .factionTitles
# (BT 0.83.0). Update both together. Index 0 = 1st place.
DEFAULT_WEEKLY_TITLES = (
    "Legendary Survivor",
    "Elite Survivor",
    "Master Survivor",
    "Veteran Survivor",
    "Rising Survivor",
)
DEFAULT_FACTION_TITLES = (
    "Legendary Faction",
    "Elite Faction",
    "Master Faction",
    "Veteran Faction",
    "Rising Faction",
)

# Title-id prefixes in a player's `titles` list (BT WeeklyRanking.TITLE_PREFIX,
# FactionWeekly.PREFIX).
_WEEKLY_TITLE_PREFIX = "weekly:"
_FACTION_TITLE_PREFIX = "fweekly:"

# Places that hold a weekly title (BT WeeklyRanking.TITLE_COUNT).
TITLE_COUNT = 5

_CATEGORIES = ("wealth", "kills", "quests", "events")

# The export changes every 5-10 minutes; a minute of caching is plenty.
_CACHE_TTL = 60.0

_cache: dict = {"data": None, "at": 0.0}

# Under SFTP_LUA_DIR (BT2 via BLib2.Files, scope "server").
EXPORT = "BLib2/mods/barangaytales2/progression.json"


def export_path(bot) -> str:
    """BT_PROGRESSION_PATH, else {SFTP_LUA_DIR}/EXPORT ("" when neither is set)."""
    override = (getattr(bot.config, "BT_PROGRESSION_PATH", "") or "").strip()
    if override:
        return override
    lua = getattr(bot.config, "SFTP_LUA_DIR", "") or ""
    return f"{lua.rstrip('/')}/{EXPORT}" if lua else ""


async def resolve_export_path(bot) -> str:
    """BT_PROGRESSION_PATH, else where BLib2 keeps the export (42.23: mod_storage/blib2/, else Lua/)."""
    override = (getattr(bot.config, "BT_PROGRESSION_PATH", "") or "").strip()
    if override or not export_path(bot):
        return override or ""
    try:
        return await game_files.read_path_or(EXPORT, export_path(bot))
    except Exception:
        return export_path(bot)


# The only parts of the export the bot reads. The rest (per-player stats,
# windows, achievements, definitions) is most of the file, and the parsed copy
# stays in memory between reads, so it is dropped right after parsing.
_PLAYER_KEYS = ("displayName", "titles", "equippedTitle", "rep", "repTier")
_FACTION_KEYS = ("name", "rep", "weeklyRep", "repTier", "members")
_RANKING_KEYS = ("weekId", "leaderboard", "history", "titles", "factionTitles")


def slim(data: dict) -> dict:
    """Keep only what bt_progression's shaping functions read."""
    def pick(obj, keys):
        return {k: obj[k] for k in keys if k in obj} if isinstance(obj, dict) else obj

    out = {"generatedAt": data.get("generatedAt")}
    wr = data.get("weeklyRanking")
    if isinstance(wr, dict):
        out["weeklyRanking"] = pick(wr, _RANKING_KEYS)
    for key, keys in (("players", _PLAYER_KEYS), ("factions", _FACTION_KEYS)):
        section = data.get(key)
        if isinstance(section, dict):
            out[key] = {k: pick(v, keys) for k, v in section.items()}
            defs = _definition_ids(data, "personal" if key == "players" else "faction")
            for k, v in section.items():
                if isinstance(v, dict):
                    out[key][k]["deeds"] = _deeds(v.get("achievements"), defs)
    tiers = data.get("reputation")
    if isinstance(tiers, dict):
        out["reputation"] = pick(tiers, ("personal",))
    goals = title_goals(data)
    if goals:
        out["titleGoals"] = goals
        for k, v in (data.get("players") or {}).items():
            if isinstance(v, dict) and isinstance(v.get("achievements"), dict):
                out["players"][k]["goals"] = _goal_state(v["achievements"], goals)
    return out


_GOAL = re.compile(r"\d[\d,]*")


def title_goals(data: dict) -> dict:
    """The achievements that give a title for a number of something, read from their own words:
    {id: {title, need, kind}}; the same `kind` ("Kill # zombies") is one row of titles."""
    defs = data.get("achievementDefinitions")
    out = {}
    for d in _as_list(defs.get("personal")) if isinstance(defs, dict) else []:
        if not isinstance(d, dict) or not d.get("id") or not d.get("title"):
            continue
        text = str(d.get("description") or "").split(".")[0].strip()
        found = _GOAL.findall(text)
        if len(found) == 1:
            out[str(d["id"])] = {"title": str(d["title"]), "need": int(found[0].replace(",", "")),
                                 "kind": _GOAL.sub("#", text)}
    return out


def _goal_state(achievements: dict, goals: dict) -> dict:
    """{id: [progress, when it was completed (epoch s; 0 = not known) or None]} of the title goals."""
    out = {}
    for gid in goals:
        a = achievements.get(gid)
        if isinstance(a, dict):
            at = _int(a.get("completedAt"))
            out[gid] = [_int(a.get("progress")), (at // 1000 if at > 10 ** 11 else at) if a.get("completed") is True else None]
    return out


def _definition_ids(data: dict, kind: str) -> set:
    defs = data.get("achievementDefinitions")
    rows = _as_list(defs.get(kind)) if isinstance(defs, dict) else []
    return {str(d["id"]) for d in rows if isinstance(d, dict) and d.get("id")}


def _deeds(achievements, defs: set) -> int:
    """Achievements done that still exist, as BT2's Hall of Deeds counts them (Deeds.lua, countAch)."""
    if not isinstance(achievements, dict):
        return 0
    return sum(1 for aid, a in achievements.items()
               if isinstance(a, dict) and a.get("completed") is True and str(aid) in defs)


async def _read_json(path: str) -> Optional[dict]:
    try:
        text = await sftp_client.get().read_text(path)
        # A few MB of JSON: parsed off the event loop, and only the slim copy comes back.
        return await asyncio.to_thread(_parse, text)
    except sftp_client.SftpError as e:
        print(f"[BTProgression] read failed ({path}): {e}")
        return None
    except ValueError as e:
        # A read that races the mod's write can see a half-written file.
        print(f"[BTProgression] bad JSON in {path}: {e}")
        return None


def _parse(text: str) -> Optional[dict]:
    data = json.loads(text)
    return slim(data) if isinstance(data, dict) else None


async def read_progression(bot, force: bool = False) -> Optional[dict]:
    """Return the parsed export, or None if it can't be read (last good copy if any)."""
    now = time.time()
    if not force and _cache["data"] is not None and now - _cache["at"] < _CACHE_TTL:
        return _cache["data"]
    path = await resolve_export_path(bot)
    data = await _read_json(path) if path else None
    if data is None:
        return _cache["data"]
    _cache["data"] = data
    _cache["at"] = now
    return data


# ---- shaping (pure: no I/O, unit-tested) ------------------------------------

def _as_list(value) -> list:
    """BT's Lua JSON encoder writes an empty array as `{}`; accept either."""
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        # Rare: a sparse Lua array becomes {"1": ..., "2": ...}.
        try:
            return [value[k] for k in sorted(value, key=int)]
        except (TypeError, ValueError):
            return []
    return []


def _int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _exported_titles(data: dict, key: str, default: tuple) -> list:
    exported = _as_list((data.get("weeklyRanking") or {}).get(key))
    by_rank = {}
    for t in exported:
        if isinstance(t, dict) and t.get("title") and _int(t.get("rank")) > 0:
            by_rank[_int(t["rank"])] = str(t["title"])
    if by_rank:
        return [by_rank.get(r) for r in range(1, max(by_rank) + 1)]
    return list(default)


def title_table(data: dict) -> list:
    """Weekly title per place as [title for 1st, 2nd, ...]."""
    return _exported_titles(data, "titles", DEFAULT_WEEKLY_TITLES)


def faction_title_table(data: dict) -> list:
    """Faction weekly title per place as [title for 1st, 2nd, ...]."""
    return _exported_titles(data, "factionTitles", DEFAULT_FACTION_TITLES)


def title_for_rank(titles: list, rank: int) -> Optional[str]:
    return titles[rank - 1] if 1 <= rank <= len(titles) else None


def _held(player: dict, prefix: str) -> Optional[str]:
    for t in _as_list(player.get("titles")):
        tid = t.get("id") if isinstance(t, dict) else None
        if isinstance(tid, str) and tid.startswith(prefix):
            return tid[len(prefix):]
    return None


def held_weekly_title(player: dict) -> Optional[str]:
    """The weekly title a player holds right now (won last week), or None."""
    return _held(player, _WEEKLY_TITLE_PREFIX)


def held_faction_title(player: dict) -> Optional[str]:
    """The faction weekly title a player's faction holds right now, or None."""
    return _held(player, _FACTION_TITLE_PREFIX)


def fire_rank(holder_place: Optional[int], rp: int = 0) -> int:
    """BT Notebook.fireTier: title holder places 1-5 -> 6 (Inferno) .. 2 (Spark),
    anyone else with RP this week -> 1 (Fuel), else 0."""
    if holder_place and 1 <= holder_place <= TITLE_COUNT:
        return 7 - holder_place
    return 1 if rp > 0 else 0


def last_finalized(data: dict) -> Optional[tuple]:
    """(weekId, history entry) of the last finalized week, or None.

    BT picks the entry with the newest `finalizedAt` (WeeklyRanking.lastFinalized);
    week ids ("YYYY-Wnn") break ties and cover entries without it.
    """
    wr = data.get("weeklyRanking") or {}
    history = wr.get("history") if isinstance(wr.get("history"), dict) else {}
    past = [(wid, h) for wid, h in history.items()
            if isinstance(h, dict) and wid != wr.get("weekId")]
    if not past:
        return None
    return max(past, key=lambda e: (_int(e[1].get("finalizedAt")), e[0]))


def title_holders(data: dict) -> dict:
    """{player: place} for last week's top 5 who still hold their weekly title
    (BT WeeklyRanking.GetTitleHolders)."""
    data = data or {}
    players = data.get("players") if isinstance(data.get("players"), dict) else {}
    last = last_finalized(data)
    holders = {}
    for r in _as_list((last[1] if last else {}).get("top5")):
        if not isinstance(r, dict) or not r.get("player") or not r.get("title"):
            continue
        pid = str(r["player"])
        if held_weekly_title(players.get(pid) or {}) == r["title"]:
            holders[pid] = _int(r.get("rank"))
    return holders


def faction_leaderboard(data: dict, limit: Optional[int] = None) -> dict:
    """This week's faction standings and last week's faction title holders.

    Returns:
      {
        "titles": ["Legendary Faction", ...],
        "rows": [{rank, faction, name, rp, members, title}],   # every faction with weekly RP != 0
        "lastWeek": {"weekId", "rows": [{rank, faction, name, rp, title}]} | None,
      }
    """
    data = data or {}
    factions = data.get("factions") if isinstance(data.get("factions"), dict) else {}
    titles = faction_title_table(data)

    def name_of(fid):
        f = factions.get(fid) or {}
        return str(f.get("name") or fid)

    # BT WeeklyRanking.computeFactionLeaderboard: rp != 0, rp desc, id asc.
    standing = []
    for fid, f in factions.items():
        if isinstance(f, dict) and _int(f.get("weeklyRep")) != 0:
            standing.append((str(fid), _int(f.get("weeklyRep")), f))
    standing.sort(key=lambda e: (-e[1], e[0]))
    rows = []
    for i, (fid, rp, f) in enumerate(standing, 1):
        rows.append({
            "rank": i,
            "faction": fid,
            "name": name_of(fid),
            "rp": rp,
            "members": len(_as_list(f.get("members"))),
            # Only a faction with positive weekly RP is handed a title.
            "title": title_for_rank(titles, i) if rp > 0 else None,
        })
    if limit is not None:
        rows = rows[:max(0, limit)]

    last_week = None
    last = last_finalized(data)
    if last:
        lw_rows = []
        for r in _as_list(last[1].get("factionTop5")):
            if not isinstance(r, dict) or not r.get("faction"):
                continue
            lw_rows.append({
                "rank": _int(r.get("rank")),
                "faction": str(r["faction"]),
                "name": name_of(str(r["faction"])),
                "rp": _int(r.get("rp")),
                "title": r.get("title"),
            })
        lw_rows.sort(key=lambda row: row["rank"])
        if lw_rows:
            last_week = {"weekId": last[0], "rows": lw_rows}

    return {"titles": titles, "rows": rows, "lastWeek": last_week}


def weekly_leaderboard(data: dict, limit: Optional[int] = None) -> dict:
    """Shape the weekly RP leaderboard with the title each place earns.

    Returns:
      {
        "weekId": "2026-W40" | None,
        "generatedAt": epoch seconds (0 if unknown),
        "titles": ["Legendary Survivor", ...],         # place 1..N
        "rows": [{rank, player, displayName, rp, categories{wealth,kills,quests,events},
                  characterKills, # zombies their current character killed (BT2's export, the
                                  # game's own counter); None when the export doesn't have it
                  title,          # title this place earns if the week ended now (top 5)
                  heldTitle,      # weekly title the player holds now (from last week)
                  fire}],         # fire rank 0-6 (BT Notebook.fireTier)
        "lastWeek": {"weekId", "rows": [{rank, player, displayName, rp, title, holds}]} | None,
        "factions": faction_leaderboard(data),
      }
    """
    data = data or {}
    wr = data.get("weeklyRanking") or {}
    players = data.get("players") if isinstance(data.get("players"), dict) else {}
    titles = title_table(data)
    holders = title_holders(data)

    rows = []
    for r in _as_list(wr.get("leaderboard")):
        if not isinstance(r, dict) or not r.get("player"):
            continue
        pid = str(r["player"])
        rank = _int(r.get("rank")) or len(rows) + 1
        cats = r.get("categories") if isinstance(r.get("categories"), dict) else {}
        rp = _int(r.get("rp"))
        rows.append({
            "rank": rank,
            "player": pid,
            "displayName": str(r.get("displayName") or pid),
            "rp": rp,
            "categories": {c: _int(cats.get(c)) for c in _CATEGORIES},
            "characterKills": _int(r["characterKills"]) if r.get("characterKills") is not None else None,
            "title": title_for_rank(titles, rank),
            "heldTitle": held_weekly_title(players.get(pid) or {}),
            "fire": fire_rank(holders.get(pid), rp),
        })
    rows.sort(key=lambda row: row["rank"])
    if limit is not None:
        rows = rows[:max(0, limit)]

    last_week = None
    last = last_finalized(data)
    if last:
        wid, entry = last
        lw_rows = []
        for r in _as_list(entry.get("top5")):
            if not isinstance(r, dict) or not r.get("player"):
                continue
            pid = str(r["player"])
            rank = _int(r.get("rank"))
            lw_rows.append({
                "rank": rank,
                "player": pid,
                "displayName": str((players.get(pid) or {}).get("displayName") or pid),
                "rp": _int(r.get("rp")),
                # The title actually granted; fall back to the table for old rows.
                "title": r.get("title") or title_for_rank(titles, rank),
                "holds": pid in holders,
            })
        lw_rows.sort(key=lambda row: row["rank"])
        last_week = {"weekId": wid, "rows": lw_rows}

    return {
        "weekId": wr.get("weekId"),
        "generatedAt": _int(data.get("generatedAt")),
        "titles": titles,
        "rows": rows,
        "lastWeek": last_week,
        "factions": faction_leaderboard(data, limit),
    }


def leaderboard_view(data: dict) -> dict:
    """What the leaderboard panels take from the export: this week's ranking as BT2 decided it, and the Deeds.

      {"at": epoch seconds, "week": "2026-W52",
       "players":  [[player, displayName, rp], ...]       BT2's order (every active player, also 0 or below)
       "factions": [[faction id, name, rp], ...]          BT2's order (weekly RP other than 0)
       "deeds":    {"p": [[player, n], ...], "f": [[faction id, n], ...]}   n > 0, in the Hall of Deeds' order
       "members":  {faction id: how many}, "names": {faction id: name}}

    Small enough to keep in leaderboards.db, so the panels work while the game server is off."""
    board = weekly_leaderboard(data)
    players = data.get("players") if isinstance(data.get("players"), dict) else {}
    factions = data.get("factions") if isinstance(data.get("factions"), dict) else {}

    def deeds(section):
        rows = [(str(k), _int(v.get("deeds")), _int(v.get("rep"))) for k, v in section.items() if isinstance(v, dict)]
        rows = [r for r in rows if r[1] > 0]
        rows.sort(key=lambda r: (-r[1], -r[2], r[0]))      # Deeds.lua ORDER.ach
        return [[k, n] for k, n, _rep in rows]

    return {
        "at": board["generatedAt"], "week": board["weekId"],
        "players": [[r["player"], r["displayName"], r["rp"]] for r in board["rows"]],
        "factions": [[r["faction"], r["name"], r["rp"]] for r in board["factions"]["rows"]],
        "deeds": {"p": deeds(players), "f": deeds(factions)},
        "members": {str(k): len(_as_list(v.get("members"))) for k, v in factions.items() if isinstance(v, dict)},
        "names": {str(k): str(v.get("name") or "") for k, v in factions.items() if isinstance(v, dict)},
    }


def people_view(data: dict) -> dict:
    """What the survivor cards take from the export, small enough to keep in leaderboards.db:

      {"at": epoch seconds, "tiers": [[least Reputation, name], ...], "holders": {title id: how many have it},
       "goals": title_goals(data),
       "people": {player: {rep, tier, fire, kills, title: [id, name] or None, also, goals: {id: [progress, at]}}}}"""
    data = data or {}
    players = data.get("players") if isinstance(data.get("players"), dict) else {}
    goals = data.get("titleGoals") or title_goals(data)
    places = title_holders(data)
    week = {str(r["player"]): r for r in _as_list((data.get("weeklyRanking") or {}).get("leaderboard"))
            if isinstance(r, dict) and r.get("player")}
    holders, people = {}, {}
    for pid, p in players.items():
        if not isinstance(p, dict):
            continue
        owned = [t for t in _as_list(p.get("titles")) if isinstance(t, dict) and isinstance(t.get("id"), str)]
        for t in owned:
            holders[t["id"]] = holders.get(t["id"], 0) + 1
        worn = p.get("equippedTitle")
        name = title_name(p, worn)
        state = p.get("goals") or _goal_state(p.get("achievements") or {}, goals)
        rest = [t["id"] for t in owned if t["id"] != worn]
        rest.sort(key=lambda i: -((state.get(i) or [0, 0])[1] or 0))      # the newest first
        row = week.get(str(pid)) or {}
        people[str(pid)] = {
            "rep": _int(p.get("rep")), "tier": str(p.get("repTier") or ""),
            "fire": fire_rank(places.get(pid), _int(row.get("rp"))),
            "kills": _int(row["characterKills"]) if row.get("characterKills") is not None else None,
            "title": [worn, name] if name else None,
            "also": next((n for n in (title_name(p, i) for i in rest) if n), None),
            "goals": {k: v for k, v in state.items() if v[0] or v[1] is not None},
        }
    tiers = data.get("reputation") if isinstance(data.get("reputation"), dict) else {}
    tiers = [[_int(t.get("min")), str(t["name"])] for t in _as_list(tiers.get("personal")) if isinstance(t, dict) and t.get("name")]
    return {"at": _int(data.get("generatedAt")), "tiers": sorted(tiers), "holders": holders, "goals": goals, "people": people}


def title_name(player: dict, title_id) -> Optional[str]:
    """Display name of one of a player's title ids (from their `titles` list)."""
    if not isinstance(title_id, str) or not title_id:
        return None
    for t in _as_list(player.get("titles")):
        if isinstance(t, dict) and t.get("id") == title_id and t.get("name"):
            name = str(t["name"])
            # A weekly title without its own definition is named by its id.
            for prefix in (_WEEKLY_TITLE_PREFIX, _FACTION_TITLE_PREFIX):
                if name.startswith(prefix):
                    name = name[len(prefix):]
            return name
    for prefix in (_WEEKLY_TITLE_PREFIX, _FACTION_TITLE_PREFIX):
        if title_id.startswith(prefix):
            return title_id[len(prefix):]
    return None


def player_title(player: dict) -> Optional[str]:
    """The title a player wears in game, else their Reputation rank."""
    return title_name(player, player.get("equippedTitle")) or (
        str(player["repTier"]) if player.get("repTier") and player.get("repTier") != "Unknown" else None)


BOARD_PERIODS = ("week", "lastweek", "alltime")
BOARD_SIZE = 5


def reputation_board(data: dict, kind: str = "personal", period: str = "week") -> dict:
    """Top 5 for the reputation board image (rep_board.py).

    kind:   "personal" (players) or "faction".
    period: "week" (weekly RP, the ranking that hands out titles),
            "lastweek" (the last finalized week's top 5: the winners, their
            RP that week and the title they were granted) or
            "alltime" (lifetime Reputation).

    Returns {"kind", "period", "weekId", "rows": [{place, name, title, value,
    players}]}: `name` is the PZ username (BT player id) or the faction name,
    `title` the player's worn title (else Reputation rank) or the faction's
    weekly title (else its rank) - for "lastweek", the title granted - and `players` the PZ usernames whose Discord
    avatars stand for the row (the player, or a faction's top members).
    """
    data = data or {}
    players = data.get("players") if isinstance(data.get("players"), dict) else {}
    factions = data.get("factions") if isinstance(data.get("factions"), dict) else {}
    weekly = period != "alltime"
    rows = []
    week_id = (data.get("weeklyRanking") or {}).get("weekId")

    if period == "lastweek":
        last = last_finalized(data)
        week_id = last[0] if last else None
        key = "factionTop5" if kind == "faction" else "top5"
        winners = [r for r in _as_list((last[1] if last else {}).get(key)) if isinstance(r, dict)]
        winners = [r for r in winners if r.get("faction" if kind == "faction" else "player")]
        winners.sort(key=lambda r: _int(r.get("rank")) or 99)
        for r in winners[:BOARD_SIZE]:
            place = _int(r.get("rank"))
            if not 1 <= place <= BOARD_SIZE:
                continue
            if kind == "faction":
                fid = str(r["faction"])
                f = factions.get(fid) or {}
                members = [str(m) for m in _as_list(f.get("members"))]
                members.sort(key=lambda m: (-_int((players.get(m) or {}).get("rep")), m))
                rows.append({"place": place, "name": str(f.get("name") or fid),
                             "title": r.get("title"), "value": _int(r.get("rp")), "players": members})
            else:
                pid = str(r["player"])
                rows.append({"place": place, "name": pid, "title": r.get("title"),
                             "value": _int(r.get("rp")), "players": [pid]})
    elif kind == "faction":
        held = {}
        last = last_finalized(data)
        for r in _as_list((last[1] if last else {}).get("factionTop5")):
            if isinstance(r, dict) and r.get("faction") and r.get("title"):
                held[str(r["faction"])] = str(r["title"])
        key = "weeklyRep" if weekly else "rep"
        ranked = [(str(fid), _int(f.get(key)), f) for fid, f in factions.items() if isinstance(f, dict)]
        ranked = [e for e in ranked if e[1] != 0] if weekly else ranked
        ranked.sort(key=lambda e: (-e[1], e[0]))
        for place, (fid, value, f) in enumerate(ranked[:BOARD_SIZE], 1):
            members = [str(m) for m in _as_list(f.get("members"))]
            members.sort(key=lambda m: (-_int((players.get(m) or {}).get("rep")), m))
            tier = f.get("repTier") if f.get("repTier") != "Unknown" else None
            rows.append({"place": place, "name": str(f.get("name") or fid),
                         "title": held.get(fid) or tier, "value": value, "players": members})
    else:
        if weekly:
            ranked = [(r["player"], r["rp"]) for r in weekly_leaderboard(data)["rows"]]
        else:
            ranked = sorted(((str(pid), _int(p.get("rep"))) for pid, p in players.items()
                             if isinstance(p, dict)), key=lambda e: (-e[1], e[0]))
        for place, (pid, value) in enumerate(ranked[:BOARD_SIZE], 1):
            rows.append({"place": place, "name": pid, "title": player_title(players.get(pid) or {}),
                         "value": value, "players": [pid]})

    return {"kind": "faction" if kind == "faction" else "personal",
            "period": period if period in BOARD_PERIODS else "week",
            "weekId": week_id,
            "rows": rows}


def ladder_ranks(data: dict) -> dict:
    """{BT player id (PZ username): rank} — BT's fire ranks (`fire_rank`) for
    every current title holder and every player with RP this week."""
    data = data or {}
    holders = title_holders(data)
    ranks = {pid: fire_rank(place) for pid, place in holders.items()}
    for r in _as_list((data.get("weeklyRanking") or {}).get("leaderboard")):
        if isinstance(r, dict) and r.get("player") and _int(r.get("rp")) > 0:
            pid = str(r["player"])
            ranks[pid] = max(ranks.get(pid, 0), fire_rank(holders.get(pid), _int(r.get("rp"))))
    return {pid: rank for pid, rank in ranks.items() if rank > 0}


async def get_ladder_ranks(bot, force: bool = False) -> Optional[dict]:
    """Read the export and return `ladder_ranks(...)`, or None if unavailable."""
    data = await read_progression(bot, force)
    if data is None:
        return None
    return ladder_ranks(data)


async def get_weekly_leaderboard(bot, limit: Optional[int] = None,
                                 force: bool = False) -> Optional[dict]:
    """Read the export and return `weekly_leaderboard(...)`, or None if unavailable."""
    data = await read_progression(bot, force)
    if data is None:
        return None
    return weekly_leaderboard(data, limit)
