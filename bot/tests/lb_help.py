"""Shared by the leaderboard tests: a store filled from BLib2's sample files, and a view of the BT2 export."""

import json
import os
import sys
import zlib
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import lb_boards  # noqa: E402
import lb_files  # noqa: E402
import lb_store  # noqa: E402

SAMPLES = Path(__file__).parent / "fixtures" / "leaderboards"
WRITTEN = 1798182900                       # the sample index's writtenAt
NOW = WRITTEN + 60                         # Friday 25 Dec 2026, 15:16 in UTC+8
STEAM = "76561190000000001"


def samples() -> dict:
    return {p.name: p.read_bytes() for p in SAMPLES.glob("*.json")}


def reindex(files: dict, **changes) -> dict:
    """The same files with an index that fits them. `changes`: top-level fields, or revisions={name: n}."""
    index = json.loads(files["index.json"])
    revisions = changes.pop("revisions", {})
    index.update(changes)
    for name in list(index["files"]):
        if name not in files:
            continue
        data = files[name]
        index["files"][name].update(size=len(data), checksum=f"{zlib.adler32(data):08x}")
        if name in revisions:
            index["files"][name]["revision"] = revisions[name]
    return {**files, "index.json": json.dumps(index).encode()}


def copy_all(store, files) -> lb_files.Plan:
    todo = lb_files.plan(store, files["index.json"])
    if not todo.stop:
        for name in todo.fetch:
            lb_files.copy(store, todo.index, name, files[name])
        lb_files.finish(store, todo.index, True)
    return todo


VIEW = {
    "at": WRITTEN - 30, "week": "2026-W52",
    "players": [["tess", "Tess Lim", 2100], ["Tess", "Tess Lim", 2050], ["juan\\dela", "Juan / Dela Cruz", 1800],
                ["mang_kanor", "Kanor <b>Reyes</b>", 900], ["bob", "Bob O'Neil", 0]],
    "factions": [["kapit", "Kapit-Bahay", 4100], ["The Reds", "The Reds", 1800]],
    "deeds": {"p": [["tess", 31], ["bob", 12]], "f": [["kapit", 9]]},
    "members": {"kapit": 3, "The Reds": 3, "ultimos": 2},
    "names": {"kapit": "Kapit-Bahay", "The Reds": "The Reds", "ultimos": "Los Últimos 🔥"},
}


def filled(path, view=True):
    store = lb_store.Store(path)
    copy_all(store, samples())
    if view:
        store.set(lb_boards.VIEW, VIEW)
    return store
