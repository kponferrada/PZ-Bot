"""survivor_files.py: the bot's copy of the two kinds of file BLib2 writes for the survivor cards.

  BLib2/mods/blib2/characters/index.json      which character files there are
      {"format":1,"kind":"characters","at":1766733300,
       "characters":{"<player key>":{"file":"c12.json","at":1766733300}},
       "deaths":[{"player":"<player key>","at":1766733300,"file":"d481.json"}]}        the newest deaths
  BLib2/mods/blib2/characters/<file>          one character: profession, traits, skills, look
  BLib2/mods/blib2-economy/economy.json       every wallet

They are kept in `survivors.db` (SQLite), so the cards also work while the game server is off, together with the
resident numbers and small notes. Until BLib2 writes these files everything here is simply empty.

Player keys can hold a Steam ID. They stay in here and in `survivor_records`; nothing of them goes on a card.
Every call is plain blocking work: use `asyncio.to_thread` from the bot.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from pathlib import Path
from typing import Optional

DB_PATH = Path(__file__).parent / "survivors.db"
FORMAT = 1
FOLDER = "BLib2/mods/blib2/characters"
INDEX = f"{FOLDER}/index.json"
ECONOMY = "BLib2/mods/blib2-economy/economy.json"
MAX_BYTES = 4 * 1024 * 1024
DEATHS_KEPT = 500

_FILE = re.compile(r"[A-Za-z0-9_\-]{1,80}\.json", re.ASCII)
_SCHEMA = """
CREATE TABLE IF NOT EXISTS sheets (key TEXT PRIMARY KEY, at INTEGER NOT NULL, data TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS deaths (key TEXT, at INTEGER, data TEXT NOT NULL, PRIMARY KEY (key, at)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS residents (season TEXT, key TEXT, number INTEGER, PRIMARY KEY (season, key)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS notes (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
"""


class BadFile(ValueError):
    """Not a whole file of this format: keep what is there."""


def _doc(data: bytes, kind: str) -> dict:
    try:
        doc = json.loads(data.decode("utf-8"))
    except ValueError as e:
        raise BadFile(f"not JSON: {e}") from None
    if not isinstance(doc, dict) or doc.get("kind") != kind:
        raise BadFile(f"not a file of the kind {kind}")
    if doc.get("format") != FORMAT:
        raise BadFile(f"format {doc.get('format')}, this bot knows {FORMAT}")
    return doc


def _int(value) -> int:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value == value \
        and abs(value) < 1e15 else 0


def read_index(data: bytes) -> dict:
    """-> {"characters": {key: (file, at)}, "deaths": [(key, at, file)]}; odd entries are left out."""
    doc = _doc(data, "characters")
    people = doc.get("characters")
    out = {"characters": {}, "deaths": []}
    for key, c in (people.items() if isinstance(people, dict) else ()):
        if isinstance(c, dict) and _FILE.fullmatch(str(c.get("file"))):
            out["characters"][key] = (c["file"], _int(c.get("at")))
    for d in doc.get("deaths") if isinstance(doc.get("deaths"), list) else ():
        if isinstance(d, dict) and isinstance(d.get("player"), str) and _FILE.fullmatch(str(d.get("file"))):
            out["deaths"].append((d["player"], _int(d.get("at")), d["file"]))
    return out


def read_character(data: bytes, key: str) -> dict:
    """One character, for the player the index names it for."""
    doc = _doc(data, "character")
    if doc.get("player") != key:
        raise BadFile("the character of another player")
    return doc


def read_economy(data: bytes) -> dict:
    """-> {at, by, scale, hidden, wallets: {key: money}, net, lost}; money in whole units."""
    doc = _doc(data, "economy")
    money = doc.get("money") if isinstance(doc.get("money"), dict) else {}
    scale = 100 if money.get("unit") == "cents" else 1
    wallets = {}
    for w in doc.get("wallets") if isinstance(doc.get("wallets"), list) else ():
        if isinstance(w, dict) and isinstance(w.get("player"), str):
            wallets[w["player"]] = max(0, _int(w.get("money"))) // scale
    days, lost = doc.get("days30"), doc.get("dropped")
    return {"at": _int(doc.get("at")), "by": str(doc.get("by") or ""), "hidden": doc.get("amountsHidden") is not False,
            "wallets": wallets,
            "net": round((_int(days.get("in")) - _int(days.get("out"))) / scale) if isinstance(days, dict) else None,
            "lost": {"wallets": _int(lost.get("wallets")), "money": _int(lost.get("money")) // scale}
            if isinstance(lost, dict) else None}


class Store:
    def __init__(self, path=DB_PATH):
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        with self._lock, self._db:
            self._db.executescript(_SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _rows(self, sql: str, args=()) -> list:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def _do(self, sql: str, args=()) -> None:
        with self._lock, self._db:
            self._db.execute(sql, args)

    # ---- characters ------------------------------------------------------------

    def wanted(self, index: dict, most: int = 40) -> list:
        """What to fetch for an index: [("sheet" | "death", key, at, file)], deaths first."""
        have = dict(self._rows("SELECT key, at FROM sheets"))
        dead = set(self._rows("SELECT key, at FROM deaths"))
        todo = [("death", k, at, f) for k, at, f in index["deaths"] if (k, at) not in dead]
        todo += [("sheet", k, at, f) for k, (f, at) in index["characters"].items() if have.get(k) != at]
        return todo[:most]

    def put(self, what: str, key: str, at: int, doc: dict) -> None:
        table = "deaths" if what == "death" else "sheets"
        self._do(f"INSERT OR REPLACE INTO {table} (key, at, data) VALUES (?, ?, ?)", (key, at, json.dumps(doc)))

    def forget_others(self, index: dict) -> None:
        """Characters the server no longer has (a new world), and old deaths."""
        gone = [k for (k,) in self._rows("SELECT key FROM sheets") if k not in index["characters"]]
        with self._lock, self._db:
            self._db.executemany("DELETE FROM sheets WHERE key = ?", [(k,) for k in gone])
            self._db.execute("DELETE FROM deaths WHERE at < (SELECT MIN(at) FROM (SELECT at FROM deaths ORDER BY at DESC "
                             "LIMIT ?))", (DEATHS_KEPT,))

    def sheet(self, key: str) -> Optional[dict]:
        rows = self._rows("SELECT data FROM sheets WHERE key = ?", (key,))
        return json.loads(rows[0][0]) if rows else None

    def sheets(self) -> dict:
        return {k: json.loads(d) for k, d in self._rows("SELECT key, data FROM sheets")}

    def death(self, key: str, at: float, within: float = 900) -> Optional[dict]:
        """The character that died nearest to a time by the game server's clock."""
        rows = self._rows("SELECT data FROM deaths WHERE key = ? AND ABS(at - ?) <= ? ORDER BY ABS(at - ?) LIMIT 1",
                          (key, at, within, at))
        return json.loads(rows[0][0]) if rows else None

    # ---- residents and notes -----------------------------------------------------

    def number(self, season: str, key: str) -> int:
        """The resident number of a player: counted as they are first seen. It says nothing about who they are."""
        with self._lock, self._db:
            row = self._db.execute("SELECT number FROM residents WHERE season = ? AND key = ?", (season, key)).fetchone()
            if row:
                return row[0]
            n = self._db.execute("SELECT COALESCE(MAX(number), 0) + 1 FROM residents WHERE season = ?", (season,)).fetchone()[0]
            self._db.execute("INSERT INTO residents VALUES (?, ?, ?)", (season, key, n))
            return n

    def get(self, key: str, default=None):
        rows = self._rows("SELECT value FROM notes WHERE key = ?", (key,))
        return json.loads(rows[0][0]) if rows else default

    def set(self, key: str, value) -> None:
        self._do("INSERT OR REPLACE INTO notes VALUES (?, ?)", (key, json.dumps(value)))
