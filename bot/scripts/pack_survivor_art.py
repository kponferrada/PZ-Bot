"""Pack the game's and mods' art that the survivor cards and studio draw with, to copy to the bot's server by hand.

    python scripts/pack_survivor_art.py <where to>.art.zip <mod's media folder> [...] <game's media folder>

The folders go in the order of SURVIVOR_ART_DIRS: mods before the game. In the zip each gets a numbered folder:
unpack it on the server, outside the bot's repository, and set SURVIVOR_ART_DIRS to "<there>/1;<there>/2;...".
Only files the renderer reads are taken. It is other people's art: keep it private, never in this public repository.
"""

from __future__ import annotations

import argparse
import re
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE / "survivor_cards"), str(HERE)]

import survivor_studio as S  # noqa: E402

REPOSITORY = HERE.parent.parent
KINDS = {"models_x": (".x", ".fbx"), "textures": (".png",), "clothing": (".xml",), "hairstyles": (".xml",)}
LUA = ("lua/shared/NPCs/BodyLocations.lua", "lua/shared/NPCs/AttachedLocations.lua", "lua/shared/Translate/EN/ItemName.json")
POSES = {f"{p.lower()}.x" for p in S.POSES.values()}
SCRIPT = re.compile(r"ClothingItem|WeaponSprite|StaticModel|(?m:^\s*model\s)")
LEFT_OUT = {"printmedia", "vehicles"}                          # big, and never on a survivor
STORED = (".png",)                                             # small already


def wanted(root: Path):
    """The files of one media folder that the renderer reads."""
    for folder in sorted(root.iterdir()):
        kind = folder.name.lower()
        if not folder.is_dir():
            continue
        if kind in KINDS:
            yield from (p for p in sorted(folder.rglob("*")) if p.suffix.lower() in KINDS[kind] and p.is_file()
                        and p.relative_to(folder).parts[0].lower() not in LEFT_OUT)
        elif kind == "anims_x":
            yield from (p for p in sorted(folder.glob("[Bb]ob/*")) if p.name.lower() in POSES)
        elif kind == "scripts":
            yield from (p for p in sorted(folder.rglob("*.txt")) if SCRIPT.search(p.read_text(encoding="utf8", errors="replace")))
    yield from (p for p in map(root.joinpath, LUA) if p.is_file())
    yield from sorted((root / "lua/shared").glob("*BodyLocations*.lua"))


def pack(target: Path, roots: list) -> tuple:
    """-> (files, bytes before packing)"""
    target = target.resolve()
    if target.is_relative_to(REPOSITORY):
        raise SystemExit("Not inside the bot's repository: it is public and this is other people's art.")
    if not target.name.endswith(".art.zip"):
        raise SystemExit("Name it <something>.art.zip.")
    files = size = 0
    part = target.with_name(target.name + ".part")
    with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=5) as z:
        for i, root in enumerate(roots, 1):
            for p in wanted(root):
                kind = zipfile.ZIP_STORED if p.suffix.lower() in STORED else None
                z.write(p, f"{i}/{p.relative_to(root).as_posix()}", kind)
                files, size = files + 1, size + p.stat().st_size
    part.replace(target)
    return files, size


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("target", type=Path)
    a.add_argument("media", type=Path, nargs="+")
    a = a.parse_args()
    for m in a.media:
        if not m.is_dir():
            raise SystemExit(f"No such folder: {m}")
    files, size = pack(a.target, a.media)
    print(f"{files:,} files, {size / 1e6:,.0f} MB, packed {a.target.stat().st_size / 1e6:,.0f} MB: {a.target}")


if __name__ == "__main__":
    main()
