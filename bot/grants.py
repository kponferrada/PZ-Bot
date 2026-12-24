"""grants.py — item grants and kits: the data and the bridge, without Discord.

A grant gives one item, or one package holding a kit's items, to a fixed list
of names. BLib2 Admin does it (blib2-admin `Grants.lua`, verbs `itemcheck`,
`grant`, `grantstatus`, `faction`, `grantsay`, `kitput`, `kitdrop`, `kitlist`).

Never twice: the bot makes one id for the grant and writes the grant to
`item_grants.json` before it sends anything. The server writes every name down
before it gives, and never pays a name twice under one id. So after a timeout
or a restart of either side the bot only has to ask `grantstatus`. A name
without an answer is "not known yet"; it is never counted as received and
never sent again by itself under a new id.

Kits live here, in `item_kits.json` (written to a temporary file and moved in
place). The server gets a copy, so staff in the game can give one too (Staff
Console > Rewards > Give a kit). Players never see them. Both files are
runtime data: gitignored, and `/seasonreset` leaves them alone.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import time
from pathlib import Path

import lua_bridge

KITS_FILE = Path(__file__).parent / "item_kits.json"
GRANTS_FILE = Path(__file__).parent / "item_grants.json"

MAX_ROWS = 25            # kinds of item in a kit made here
MAX_COUNT = 100          # of one item (blib2-admin KitRules MAX_Q)
MAX_UNITS = 400          # items in one package (MAX_UNITS)
MAX_WEIGHT = 50          # kg (MAX_WEIGHT)
MAX_KITS = 75
NAME_MAX = 40
DESC_MAX = 300
COMMAND_MAX = 4000       # BLib2.BotBridge reads 4096
ITEMS_MAX = 1900
SETTLE_SECONDS = 6 * 3600
RATE_WAIT = 15.0

ITEM_RE = re.compile(r"^[A-Za-z0-9_\-]+(\.[A-Za-z0-9_\-]+)?$")

# what the server says of one player; the bot adds the last two
RECEIVED = "ok"
UNKNOWN = "unknown"      # no answer yet
NOT_RUN = "not_run"      # the server never took it, or refused it whole: nothing given
WORDS = {
    "partial": "Received only a part",
    "no_room": "No room",
    "dead": "Dead",
    "left": "Not online",
    "failed": "The game did not make it",
    NOT_RUN: "Not given",
    "held": "Waits for their next login",
    "unsure": "Not known, the server stopped in between",
    UNKNOWN: "Not known yet",
}
RETRY = ("no_room", "dead", "left", "failed", NOT_RUN)   # certain that nothing was given
OLD_SERVER = ("This server's BLib2 Admin is older than this command. Update BLib2 on the server first; "
              "nothing was given.")
NO_ANSWER = ("No answer from the game: the server may be down or restarting, or BLib2 Admin's Discord bridge is off "
             "(setting DiscordBridge).")


class GrantError(Exception):
    """Text for the person who asked."""


# ---- items ------------------------------------------------------------------

def parse_items(text: str, max_rows: int = MAX_ROWS) -> list[tuple[str, int]]:
    """The form's lines -> [(item id, count)]. One item a line: `Base.Nails 30`
    (also `Base.Nails x30`, `Base.Nails=30`, `30 x Base.Nails`; no number: 1)."""
    out: dict[str, int] = {}
    for n, line in enumerate((text or "").replace(";", "\n").replace(",", "\n").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        m = (re.fullmatch(r"(?P<id>\S+?)(?:\s*=\s*|\s+x?\s*)(?P<n>\d+)", line)
             or re.fullmatch(r"(?P<n>\d+)\s*x?\s+(?P<id>\S+)", line) or re.fullmatch(r"(?P<id>\S+)", line))
        item = m.group("id") if m else ""
        if not ITEM_RE.match(item):
            raise GrantError(f"Line {n} is not an item: `{clean(line, 60)}`. Write the item id, then how many.")
        count = int(m.groupdict().get("n") or 1)
        out[item] = out.get(item, 0) + count
        if not 1 <= out[item] <= MAX_COUNT:
            raise GrantError(f"`{item}`: from 1 to {MAX_COUNT} of one item.")
    if not out:
        raise GrantError("Write at least one item.")
    if len(out) > max_rows:
        raise GrantError(f"At most {max_rows} different items.")
    if sum(out.values()) > MAX_UNITS:
        raise GrantError(f"At most {MAX_UNITS} items in one package.")
    items = list(out.items())
    if len(items_arg(items)) > ITEMS_MAX:
        raise GrantError("The item list is too long for one command. Use fewer kinds.")
    return items


def items_arg(items) -> str:
    return ";".join(f"{i}={n}" for i, n in items)


def split_items(text: str) -> list[tuple[str, int]]:
    out = []
    for part in (text or "").split(";"):
        item, _, n = part.partition("=")
        if item and n.isdigit():
            out.append((item, int(n)))
    return out


def units(items) -> int:
    return sum(n for _, n in items)


def clean(text: str, limit: int) -> str:
    """One line without control characters or angle brackets (the game reads those as markup)."""
    s = re.sub(r"[\x00-\x1f\x7f]+", " ", str(text or "")).replace("<", "").replace(">", "")
    return " ".join(s.split())[:limit]


def command_size(command: str, **kwargs) -> int:
    """How long the command file gets (non-ASCII letters take 4 characters a byte)."""
    return len(lua_bridge._build_lua_table(command, 999999, timestamp=9999999999, protocol=2,
                                           by="\u00f1" * 64, byId="9" * 20, **kwargs))


# ---- the status file --------------------------------------------------------

def lines(text) -> list[str]:
    return [n for n in str(text or "").split("\n") if n]


def supported(status: dict | None) -> bool:
    return isinstance((status or {}).get("grants"), dict)


def online(status: dict | None) -> tuple[list[str], set[str]]:
    """(everyone online, the lower-case names of the dead)."""
    head = (status or {}).get("grants") or {}
    return lines(head.get("names")), {n.lower() for n in lines(head.get("dead"))}


def factions(status: dict | None) -> list[dict]:
    """[{name, tag, members, names}], those with someone online."""
    out = []
    for f in lua_bridge.keyed((status or {}).get("factions"), "f"):
        if isinstance(f, dict):
            out.append({"name": str(f.get("name")), "tag": str(f.get("tag") or ""), "members": int(f.get("members") or 0),
                        "names": lines(f.get("names"))})
    return out


def answer(outcome: dict, section: str) -> dict:
    """The status section a command filled, or GrantError in words."""
    r = outcome.get("result")
    if not r:
        raise GrantError(NO_ANSWER)
    if r.get("code") == "unknown_command":
        raise GrantError(OLD_SERVER)
    if not r.get("ok"):
        raise GrantError(str(r.get("message") or r.get("code") or "The server refused it."))
    data = (outcome.get("status") or {}).get(section)
    if not isinstance(data, dict) or data.get("id") != r.get("id"):
        raise GrantError("The server's answer was replaced by a newer one. Try again.")
    return data


# ---- a grant ----------------------------------------------------------------

def new_grant(*, items, names, label: str, target: str, kit: str | None = None, item_names=None, offline: bool = False,
              by: str = "", by_id: str = "", say: dict | None = None, channel_id: int = 0) -> dict:
    now = int(time.time())
    seen, unique = set(), []
    for n in names:
        if n.lower() not in seen:
            seen.add(n.lower())
            unique.append(n)
    return {"id": f"{now}-{secrets.token_hex(3)}", "at": now, "items": [list(i) for i in items], "kit": kit, "label": label,
            "item_names": dict(item_names or {}), "names": unique, "target": target, "offline": bool(offline and not kit),
            "by": by, "by_id": by_id, "say": say, "said": None, "results": {}, "channel_id": channel_id, "message_id": 0,
            "settled": False}


def rows(g: dict) -> list[dict]:
    """[{name, code, got, note}] in the order of the list; without an answer: unknown."""
    out = []
    for n in g["names"]:
        r = g["results"].get(n.lower())
        out.append(r if r else {"name": n, "code": UNKNOWN, "got": 0, "note": ""})
    return out


def missing(g: dict) -> list[str]:
    return [n for n in g["names"] if n.lower() not in g["results"]]


def received(g: dict) -> list[dict]:
    return [r for r in rows(g) if r["code"] == RECEIVED]


def merge(g: dict, section: dict | None) -> bool:
    """The server's record into the grant; False when it is another grant's."""
    if not isinstance(section, dict) or section.get("id") != g["id"]:
        return False
    asked = {n.lower() for n in g["names"]}
    for r in lua_bridge.keyed(section, "r"):
        key = str(r.get("name", "")).lower()
        if key in asked:
            g["results"][key] = {"name": str(r.get("name")), "code": str(r.get("code")), "got": int(r.get("got") or 0),
                                 "note": str(r.get("note") or "")}
    return True


def mark(g: dict, names, code: str, note: str = "") -> None:
    for n in names:
        g["results"].setdefault(n.lower(), {"name": n, "code": code, "got": 0, "note": note})


def grant_args(g: dict, names) -> dict:
    return {"grant": g["id"], "items": items_arg(g["items"]), "players": "\n".join(names), "kit": g["kit"],
            "offline": True if g["offline"] else None}


def parts(g: dict, names, max_units: int = 3000, max_players: int = 100) -> list[list[str]]:
    """The names in commands the bridge can hold (size, and items made at once)."""
    per = max(1, min(max_players, max_units // max(1, units(g["items"]))))
    out: list[list[str]] = []
    for n in names:
        if out and len(out[-1]) < per and command_size("grant", **grant_args(g, out[-1] + [n])) <= COMMAND_MAX:
            out[-1].append(n)
        else:
            out.append([n])
    return out


async def _send(command: str, g: dict, **kwargs) -> dict:
    """discord_command, waiting out the bridge's 20 commands a minute (a refused command ran nothing)."""
    for _ in range(6):
        outcome = await lua_bridge.discord_command(command, by=g.get("by"), by_id=g.get("by_id") or None, **kwargs)
        if (outcome.get("result") or {}).get("code") != "rate_limited":
            return outcome
        await asyncio.sleep(RATE_WAIT)
    return outcome


async def ask_status(g: dict) -> bool:
    """Ask the server what became of the grant. True: every name has an answer now."""
    outcome = await _send("grantstatus", g, grant=g["id"])
    r = outcome.get("result") or {}
    if r.get("code") == "not_found":
        mark(g, missing(g), NOT_RUN, "the server never got it")
    elif r.get("ok") and merge(g, (outcome.get("status") or {}).get("grant")):
        # the server has read every command sent before this one, so a name it does not hold was never run
        mark(g, missing(g), NOT_RUN, "the server never got it")
    return not missing(g)


# answers of `grant` that say nothing of the part was given
_REFUSED = ("unknown_item", "bad_args", "too_heavy", "conflict", "not_saved", "expired", "unavailable", "unknown_command",
            "stale", "protocol", "bad_command", "rate_limited")


async def run(g: dict, max_units: int = 3000, max_players: int = 100) -> None:
    """Send the grant and read who received it. Names without an answer stay unknown (`settle`)."""
    for part in parts(g, missing(g), max_units, max_players):
        for attempt in range(2):
            outcome = await _send("grant", g, **grant_args(g, part))
            r = outcome.get("result")
            if r and r.get("ok"):
                if not merge(g, (outcome.get("status") or {}).get("grant")):
                    await ask_status_of(g, part)
                break
            if r and r.get("code") in _REFUSED:
                note = OLD_SERVER if r["code"] == "unknown_command" else str(r.get("message") or r["code"])
                mark(g, part, NOT_RUN, note)
                break
            # no answer, or the command failed half way: what does the server's record say?
            if await ask_status_of(g, part) != "not_found" or attempt:
                break
        if any(n.lower() not in g["results"] for n in part):
            return      # the server is not answering: the rest is not sent, settle() finds out about all of it


async def ask_status_of(g: dict, part) -> str:
    """The record for one part, without judging the parts not sent yet -> the answer's code ("" without one)."""
    outcome = await _send("grantstatus", g, grant=g["id"])
    r = outcome.get("result") or {}
    if r.get("ok"):
        merge(g, (outcome.get("status") or {}).get("grant"))
        return "not_found" if any(n.lower() not in g["results"] for n in part) else "ok"
    return str(r.get("code") or "")


async def announce(g: dict) -> None:
    """The announcement, once the grant is settled. The server says it once a grant, and only names it paid."""
    say = g.get("say")
    if not say or g.get("said") or missing(g):
        return
    if not any(r["code"] in (RECEIVED, "partial") for r in rows(g)):
        g["said"] = "nobody"
        return
    outcome = await _send("grantsay", g, grant=g["id"], title=say["title"], message=say["message"], scope=say["scope"],
                          show=say["show"])
    r = outcome.get("result")
    if r:
        g["said"] = "ok" if r.get("ok") else str(r.get("code") or "failed")


def finished(g: dict) -> bool:
    return not missing(g) and (not g.get("say") or bool(g.get("said")))


# ---- files ------------------------------------------------------------------

def write_json(path: Path, data) -> None:
    """Written beside the file, then moved over it: a crash leaves the old file whole."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1, ensure_ascii=False)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def read_json(path: Path) -> dict:
    """The file, {} when there is none. An unreadable one is kept aside, never overwritten."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
        raise ValueError("not an object")
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        aside = path.with_suffix(f".broken-{int(time.time())}.json")
        print(f"[Grants] {path.name} is unreadable ({exc}); kept as {aside.name}")
        try:
            os.replace(path, aside)
        except OSError:
            pass
        return {}


class OpenGrants:
    """The grants without a final answer, on disk."""

    def __init__(self, path: Path = GRANTS_FILE):
        self.path = path
        self.items: dict[str, dict] = {k: v for k, v in read_json(path).get("grants", {}).items() if isinstance(v, dict)}

    def save(self, g: dict) -> None:
        if g.get("settled"):
            self.items.pop(g["id"], None)
        else:
            self.items[g["id"]] = g
        write_json(self.path, {"grants": self.items})


class Kits:
    """The kits made in Discord, on disk: {id, rev, name, desc, items, names, weight, by, by_id, at}."""

    def __init__(self, path: Path = KITS_FILE):
        self.path = path
        data = read_json(path)
        self.kits: dict[str, dict] = {k: v for k, v in data.get("kits", {}).items() if isinstance(v, dict)}
        self.dropped: list[str] = [str(i) for i in data.get("dropped", [])]

    def _write(self) -> None:
        write_json(self.path, {"kits": self.kits, "dropped": self.dropped[-200:]})

    def sorted(self) -> list[dict]:
        return sorted(self.kits.values(), key=lambda k: (k["name"].lower(), k["id"]))

    def by_name(self, name: str) -> dict | None:
        return next((k for k in self.sorted() if k["name"].lower() == name.strip().lower()), None)

    def save(self, *, name: str, desc: str, items, names: dict, weight: float, by: str, by_id: str,
             kit_id: str | None = None, rev: int | None = None) -> dict:
        name, desc = clean(name, NAME_MAX), clean(desc, DESC_MAX)
        if not name:
            raise GrantError("Give the kit a name.")
        other = self.by_name(name)
        if other and other["id"] != kit_id:
            raise GrantError(f"There is already a kit called {other['name']}.")
        old = self.kits.get(kit_id or "")
        if kit_id and not old:
            raise GrantError("This kit was deleted in the meantime.")
        if old and rev is not None and old["rev"] != rev:
            raise GrantError("Someone else changed this kit since you opened it. Open it again.")
        if not old and len(self.kits) >= MAX_KITS:
            raise GrantError(f"At most {MAX_KITS} kits. Delete one first.")
        kit = {"id": kit_id or secrets.token_hex(4), "rev": (old["rev"] if old else 0) + 1, "name": name, "desc": desc,
               "items": [list(i) for i in items], "names": dict(names), "weight": weight, "by": by, "by_id": by_id,
               "at": int(time.time())}
        before = dict(self.kits)
        self.kits[kit["id"]] = kit
        try:
            self._write()
        except OSError as exc:
            self.kits = before
            raise GrantError(f"The kit could not be written on the bot's host: {exc}") from exc
        return kit

    def delete(self, kit_id: str) -> dict | None:
        kit = self.kits.pop(kit_id, None)
        if kit:
            self.dropped.append(kit_id)
            self._write()
        return kit

    def out_of_step(self, status: dict | None) -> tuple[list[dict], list[str]]:
        """(kits the server lacks or holds in another revision, deleted ones it still holds). Kits it holds that
        this file never knew are left alone: a lost file must not empty the server. A revision newer than ours
        (this file came from a backup) moves ours past it, because the server refuses an older one."""
        if not supported(status) or not isinstance((status or {}).get("grantkits"), dict):
            return [], []
        held = {str(k.get("id")): int(k.get("rev") or 0) for k in lua_bridge.keyed(status["grantkits"], "k")}
        put = [k for k in self.sorted() if held.get(k["id"], 0) != k["rev"]]
        ahead = [k for k in put if held.get(k["id"], 0) > k["rev"]]
        for k in ahead:
            k["rev"] = held[k["id"]] + 1
        if ahead:
            self._write()
        return put, [i for i in self.dropped if i in held and i not in self.kits]


def kitput_args(kit: dict) -> dict:
    args = {"kit": kit["id"], "rev": kit["rev"], "name": kit["name"], "desc": kit["desc"], "items": items_arg(kit["items"])}
    while args["desc"] and command_size("kitput", **args) > COMMAND_MAX:
        args["desc"] = args["desc"][:len(args["desc"]) - 20] if len(args["desc"]) > 20 else ""
    return args


def game_kits(section: dict | None) -> list[dict]:
    """The kits staff made in the game (Staff Console > Rewards > Kits)."""
    out = []
    for k in lua_bridge.keyed(section, "k"):
        if isinstance(k, dict):
            out.append({"id": str(k.get("id")), "name": str(k.get("name")), "desc": str(k.get("desc") or ""),
                        "items": split_items(str(k.get("items") or "")), "names": {}, "weight": k.get("weight") or 0,
                        "shown": k.get("shown") is True, "missing": str(k.get("missing") or ""), "game": True})
    return out
