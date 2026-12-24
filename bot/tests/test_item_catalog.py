"""Item names and icons for the chat relay (item_catalog.py). The icons here are
drawn by the test: the real ones are never in this repository.

Run from bot/:  python -m pytest tests
"""

import asyncio
import io
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from PIL import Image

BOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BOT))

import chat_text  # noqa: E402
import game_files  # noqa: E402
import item_catalog as ic  # noqa: E402

LIST = "# blib2 items 1\nBase.Axe\tFire Axe\tAxe\nBase.Katana\tKatana\tKatana\nMy.Bucket\tPiña Bucket\tChickenJoy\nMy.Plain\tPlain\t\n"


def _zip(path, icons):
    with zipfile.ZipFile(path, "w") as z:
        for i, n in enumerate(icons):
            buf = io.BytesIO()
            Image.new("RGBA", (32, 20), (i, 9, 9, 255)).save(buf, "PNG")
            z.writestr(f"{n}.png", buf.getvalue())


@pytest.fixture(autouse=True)
def _fresh(monkeypatch, tmp_path):
    for k, v in {"_items": ic.parse(LIST), "_items_seen": None, "_checked_at": None, "_zip_names": {}, "_zip_seen": None,
                 "_emojis": None, "_markup": {}, "_uploads": {}, "_dead": set(), "ICONS_PATH": tmp_path / "item_icons.zip"}.items():
        monkeypatch.setattr(ic, k, v)
    _zip(ic.ICONS_PATH, ["Axe", "Katana", "Chickenjoy"])


class _Emoji:
    def __init__(self, client, name, id):
        self.client, self.name, self.id = client, name, id

    def __str__(self):
        return f"<:{self.name}:{self.id}>"

    async def delete(self):
        self.client.emojis.remove(self)


class _Client:
    def __init__(self, names=(), delay=0, fail=False):
        self.emojis = [_Emoji(self, n, i) for i, n in enumerate(names, 1)]
        self.delay, self.fail, self.made = delay, fail, 0

    async def fetch_application_emojis(self):
        return list(self.emojis)

    async def create_application_emoji(self, name, image):
        self.made += 1
        await asyncio.sleep(self.delay)
        if self.fail:
            raise RuntimeError("no")
        assert Image.open(io.BytesIO(image)).size == (64, 64)
        self.emojis.append(_Emoji(self, name, 100 + self.made))
        return self.emojis[-1]


def test_names():
    assert ic.name("Base.Axe") == "Fire Axe" and ic.name("My.Bucket") == "Piña Bucket"
    assert ic.name("Base.Nope") is None
    assert ic.parse("half a file\nBase.Axe\tAxe\tAxe") == {}
    assert chat_text.render("a", "[item:Base.Axe] [item:Base.Nope]") == "**a:** **Fire Axe** \\[item:Base.Nope\\]"
    assert chat_text.items("x [item:Base.Axe][item:Base.Nope] [item:My.Plain]") == ["Base.Axe", "My.Plain"]


def test_an_icon_goes_up_once_and_stands_before_the_name():
    c = _Client(["pzs_x_1", "em_fire_abcdef"])

    async def run():
        await ic.ensure(c, ["Base.Axe", "My.Bucket", "My.Plain", "Base.Nope"])
        await ic.ensure(c, ["Base.Axe"])

    asyncio.run(run())
    assert c.made == 2                                      # "ChickenJoy" finds Chickenjoy.png
    out = chat_text.render("a", "for [item:Base.Axe|Old_One]")
    assert re.fullmatch(r"\*\*a:\*\* for <:it_axe_[0-9a-f]{6}:101> \*\*Fire Axe \(Old One\)\*\*", out)
    assert all(re.fullmatch(r"\w{2,32}", e.name) for e in c.emojis)
    # after a restart the one on Discord is used again
    ic._markup.clear()
    ic._emojis = None
    asyncio.run(ic.ensure(c, ["Base.Axe"]))
    assert c.made == 2 and ic.icon("Base.Axe")


def test_a_slow_upload_does_not_hold_the_line_and_a_failed_one_is_left():
    c = _Client(delay=0.05)

    async def run():
        await ic.ensure(c, ["Base.Axe"], timeout=0.001)
        assert ic.icon("Base.Axe") == ""
        await ic.ensure(c, ["Base.Axe", "Base.Katana"])     # waits for the first, starts the second
        assert ic.icon("Base.Axe") and ic.icon("Base.Katana") and c.made == 2

    asyncio.run(run())
    ic._markup.clear()
    bad = _Client(fail=True)
    ic._emojis = None
    for _ in range(2):
        asyncio.run(ic.ensure(bad, ["Base.Axe"]))
    assert bad.made == 1 and ic.icon("Base.Axe") == ""


def test_the_oldest_icon_goes_when_full(monkeypatch):
    monkeypatch.setattr(ic, "MAX_ICONS", 2)
    c = _Client(["it_old_000000", "em_fire_abcdef", "it_newer_000000"])
    asyncio.run(ic.ensure(c, ["Base.Axe"]))
    names = [e.name for e in c.emojis]
    assert "it_old_000000" not in names and {"em_fire_abcdef", "it_newer_000000"} <= set(names) and len(names) == 3


def test_no_icon_file():
    ic.ICONS_PATH.unlink()
    c = _Client()
    asyncio.run(ic.ensure(c, ["Base.Axe"]))
    assert c.made == 0 and chat_text.render("a", "[item:Base.Axe]") == "**a:** **Fire Axe**"


def test_files_from_the_server(monkeypatch, tmp_path):
    _zip(tmp_path / "server.zip", ["Axe"])
    blob = (tmp_path / "server.zip").read_bytes()
    files = {ic.ITEMS_FILE: LIST.replace("Fire Axe", "Palakol").encode(), ic.ICONS_FILE: blob}
    reads = []

    class Sftp:
        async def read_text(self, path):
            reads.append(path)
            return files[path].decode()

        async def read_range(self, path, offset, size):
            reads.append(path)
            return files[path][offset:offset + size]

    async def resolve(name):
        return name, (len(files[name]), 5) if name in files else None

    monkeypatch.setattr(game_files, "resolve_read", resolve)
    monkeypatch.setattr(ic.sftp_client, "get", lambda: Sftp())
    monkeypatch.setattr(ic, "_CHUNK", 50)

    async def run():
        assert await ic.refresh() is True
        assert await ic.refresh() is False
        assert ic.name("Base.Axe") == "Palakol" and reads == [ic.ITEMS_FILE]
        assert await ic.fetch_icons() and ic.ICONS_PATH.read_bytes() == blob
        assert not await ic.fetch_icons()                   # the same file: not again
        files[ic.ICONS_FILE] = b"broken"
        assert not await ic.fetch_icons() and ic.ICONS_PATH.read_bytes() == blob

    asyncio.run(run())


def test_the_icon_file_can_not_be_committed():
    for f in ("item_icons.zip", "item_icons.part", "blib2_item_icons.zip"):
        r = subprocess.run(["git", "check-ignore", "-q", f], cwd=BOT)
        assert r.returncode in (0, 128), f                  # (128: not a git checkout)
