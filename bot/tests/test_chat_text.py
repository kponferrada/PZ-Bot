"""Chat lines between the game and Discord (chat_text.py, chat_relay.py).

fixtures/chat_words.json is written by BLib2's tools/dump_chat_words.lua from the
real ChatModel.lua. Run from bot/:  python -m pytest tests
"""

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

BOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BOT))

import chat_emoji  # noqa: E402
import chat_relay  # noqa: E402
import chat_text  # noqa: E402
import item_catalog  # noqa: E402
import lua_bridge  # noqa: E402

CASES = json.loads((BOT / "tests" / "fixtures" / "chat_words.json").read_text(encoding="utf-8"))
NAMES = {"Base.Axe": "Fire Axe", "Base.Katana": "Katana"}
FIRE, ZOMBIE, SMILE, HEART = (chat_emoji.GLYPHS[c] for c in ("fire", "zombie", "smile", "heart"))
render, from_discord = chat_text.render, chat_text.from_discord


@pytest.fixture(autouse=True)
def _no_uploads(monkeypatch):
    monkeypatch.setattr(chat_emoji, "_markup", {})
    monkeypatch.setattr(item_catalog, "_items", {})
    monkeypatch.setattr(item_catalog, "_markup", {})


@pytest.mark.parametrize("case", CASES, ids=[c["line"][:30] for c in CASES])
def test_a_line_is_read_as_the_game_reads_it(case):
    got = chat_text.words(chat_text.plain(case["line"]), NAMES.get)
    assert [[w.kind, w.text, w.glue] for w in got] == case["words"]


def test_mood_name_and_emojis():
    assert render("Midori", "gate :fire: :zombie:!", "cool") == f"{chat_emoji.GLYPHS['cool']} **Midori:** gate {FIRE} {ZOMBIE}!"
    assert render("Zai", "coming :) <3") == f"**Zai:** coming {SMILE} {HEART}"
    assert render("Zai", "hi", "not_ours") == "**Zai:** hi"
    chat_emoji._markup["fire"] = "<:em_fire_abcdef:42>"
    assert render("Zai", ":fire:") == "**Zai:** <:em_fire_abcdef:42>"


def test_times_and_unknown_codes_stay_words():
    assert render("a", "at 12:30:45") == "**a:** at 12:30:45"
    # Discord would draw its own ":unicorn:"; the game shows the words
    assert render("a", ":unicorn:") == "**a:** \\:unicorn:"


def test_items_maps_stickers():
    assert render("a", "[item:Base.ChickenFoot]") == "**a:** **Chicken Foot**"
    assert render("a", "[item:Base.Axe|Old_*Axe*]", names=NAMES.get) == "**a:** **Fire Axe (Old \\*Axe\\*)**"
    assert render("a", "at [map:8000,11400].") == \
        "**a:** at [Map 8000, 11400](<https://map.projectzomboid.com/#8000x11400>)."
    assert render("a", "look [sticker:zombie] - run") == f"**a:** look\n# {ZOMBIE}\n\\- run"
    assert render("a", "[sticker:zombie]") == f"**a:**\n# {ZOMBIE}"


@pytest.mark.parametrize("full,name", [("Base.Axe", "Axe"), ("PinoySurvivalFoods.ChickenJoyBucket", "Chicken Joy Bucket"),
                                       ("Base.x2Scope", "x2 Scope"), ("Base.223Bullets", "223 Bullets"), ("Base.VHS_Retail", "VHS Retail"),
                                       ("Base.TVDinner", "TV Dinner")])
def test_item_names_from_ids(full, name):
    assert item_catalog.name(full) == name


def test_player_text_is_never_markup():
    out = render("x_y*", "**hi** @everyone <@123> <#5> <t:1:R> ```x``` ||s|| [a:fire:](http://evil.example/a_b)")
    assert out.startswith("**x\\_y\\*:** \\*\\*hi\\*\\* @everyone \\<@123\\> \\<\\#5\\> \\<t:1:R\\> \\`\\`\\`x")
    assert "\\|\\|s\\|\\|" in out
    assert "\\[a" in out and "\\](http" in out             # no masked link
    assert render("a", "see https://x.example/a_b_c") == "**a:** see https://x.example/a_b_c"
    assert render("a", "\\*x*") == "**a:** \\\\\\*x\\*"


def test_long_lines_fit_a_discord_message():
    for c in ("fire", "zombie"):
        chat_emoji._markup[c] = f"<:em_{c}_abcdef:1234567890123456789>"
    short = render("a", ":fire: " * 40)
    assert short.count("<:em_fire") == 40
    many = render("a", ":fire: " * 100)
    assert many.count(FIRE) == 100 and "<:em" not in many     # plain ones when ours don't fit
    for text in ("*" * 1800, "word " * 600, "[item:Base.Axe] " * 400, "[map:1,2] " * 200, "\U0001f984" * 1500):
        out = render("some one", text)
        assert chat_text._length(out) <= 2000
        assert out.endswith(" ...") and len(out) > 900
        assert not out[:-4].endswith("\\") or out[:-4].endswith("\\\\")


def test_from_discord():
    assert from_discord("mall \U0001f9df\U0001f9df \U0001f525") == "mall :zombie: :zombie: :fire:"
    assert from_discord("\U0001f44d\U0001f3fd ❤️ ❤") == ":thumbsup: :heart: :heart:"
    assert from_discord("\U0001f926\U0001f3fc‍♂️") == ":facepalm:"
    assert from_discord("nice \U0001f984 <:pepehands:123> <a:dance:9>") == "nice :unicorn_face: :pepehands: :dance:"
    assert from_discord("<:em_fire_1a2b3c:9>") == ":fire:"
    assert from_discord("\U0001f1f5\U0001f1ed 1️⃣") == ":flag_ph: 1"
    assert from_discord("I <3 you </3 x<3") == "I :heart: you :broken: x<3"
    assert from_discord("a\nb  at 12:30:45 → ñ ©") == "a b at 12:30:45 → ñ ©"
    assert from_discord("see https://map.projectzomboid.com/#8000x11400") == "see https://map.projectzomboid.com/#8000x11400"


def test_every_emoji_goes_round():
    for code, glyph in chat_emoji.GLYPHS.items():
        there = from_discord(glyph)
        back = chat_text.words(there)
        assert [w.kind for w in back] == ["emoji"], code
        assert chat_emoji.GLYPHS[back[0].text].replace("️", "") == glyph.replace("️", ""), code


def test_clip_counts_bytes_and_keeps_codes_whole():
    assert chat_text.clip("abc", 3) == "abc"
    assert chat_text.clip("ñññ", 5) == "ññ"
    assert chat_text.clip("go :zombie: now", 8) == "go"
    assert chat_text.clip("at 12:30", 6) == "at 12:"


# ---- the cog -----------------------------------------------------------------

# as BLib2 Admin writes it (its tools/dump_discord_status.lua): bob has a mood, Peña none
STATUS = (BOT / "tests" / "fixtures" / "blib2_discord_status.txt").read_text(encoding="utf-8")


def test_moods_from_the_status_file(monkeypatch):
    async def yes():
        return True

    async def status():
        return lua_bridge._parse_lua_nested(STATUS)

    async def broken():
        raise OSError("sftp")

    monkeypatch.setattr(lua_bridge, "uses_blib2", yes)
    monkeypatch.setattr(lua_bridge, "read_discord_status", status)
    assert asyncio.run(lua_bridge.read_chat_moods()) == {"bob": "cool"}
    monkeypatch.setattr(lua_bridge, "read_discord_status", broken)
    assert asyncio.run(lua_bridge.read_chat_moods()) == {}


def _cog(monkeypatch, log):
    sent = []

    class Channel:
        async def send(self, msg, allowed_mentions=None):
            sent.append((msg, allowed_mentions))

    class Sftp:
        async def stat(self, path):
            return (len(log), 1)

        async def tail(self, path, pos):
            return log[pos:], len(log)

        async def newest_matching(self, *a):
            return "c.txt"

    monkeypatch.setattr(chat_relay.sftp_client, "get", lambda: Sftp())
    cog = chat_relay.ChatRelay.__new__(chat_relay.ChatRelay)
    cog.bot = SimpleNamespace(features=SimpleNamespace(is_enabled=lambda k: True), get_channel=lambda i: Channel())
    cog._active, cog._channel_id, cog._log_dir = True, 7, "Logs"
    cog._file_pos, cog._current_log, cog._buffer, cog._last_scan = 0, "c.txt", "", 0.0
    cog._moods, cog._moods_at = {}, None
    return cog, sent


def test_relay_sends_general_lines_only_and_pings_nobody(monkeypatch):
    def line(chat, author, text):
        return f"[25-12-26 23:56:01.123][info] Got message:ChatMessage{{chat={chat}, author='{author}', text='{text}'}}.\n"

    reads = []

    async def moods():
        reads.append(1)
        return {"midori": "cool"}

    monkeypatch.setattr(lua_bridge, "read_chat_moods", moods)
    cog, sent = _cog(monkeypatch, line("General", "<RGB:1,0,0>Midori", "it's :fire: @everyone") + line("Admin", "x", "secret")
                     + line("Faction", "x", "secret") + line("General", "bob", "<LINE>") + line("General", "bob", "ok"))
    asyncio.run(chat_relay.ChatRelay._tail_chat_log.coro(cog))
    assert [m for m, _ in sent] == [f"{chat_emoji.GLYPHS['cool']} **Midori:** it's {FIRE} @everyone", "**bob:** ok"]
    assert all(a is chat_relay._NO_MENTIONS for _, a in sent)
    assert reads == [1]                                     # one read for both lines


def test_an_item_line_gets_its_icon_first(monkeypatch):
    calls = []

    async def none():
        return {}

    async def refresh():
        calls.append("refresh")
        return False

    async def ensure(bot, fulls):
        calls.append(fulls)
        item_catalog._items = {"Base.Axe": ("Fire Axe", "Axe")}
        item_catalog._markup = {"axe": "<:it_axe_abcdef:7>"}

    monkeypatch.setattr(lua_bridge, "read_chat_moods", none)
    monkeypatch.setattr(item_catalog, "refresh", refresh)
    monkeypatch.setattr(item_catalog, "ensure", ensure)
    log = "[x][info] Got message:ChatMessage{chat=General, author='bob', text='%s'}.\n"
    cog, sent = _cog(monkeypatch, log % "hi" + log % "take [item:Base.Axe]")
    asyncio.run(chat_relay.ChatRelay._tail_chat_log.coro(cog))
    assert calls == ["refresh", ["Base.Axe"]]
    assert [m for m, _ in sent] == ["**bob:** hi", "**bob:** take <:it_axe_abcdef:7> **Fire Axe**"]


def test_discord_line_reaches_the_game_as_codes(monkeypatch):
    got = []

    async def relay(author, message):
        got.append((author, message))

    monkeypatch.setattr(lua_bridge, "chat_relay", relay)
    cog, _ = _cog(monkeypatch, "")
    msg = SimpleNamespace(author=SimpleNamespace(bot=False, display_name="Art \U0001f525"), channel=SimpleNamespace(id=7),
                          content="x", clean_content="go \U0001f9df <:pog:1>")
    asyncio.run(chat_relay.ChatRelay.on_message(cog, msg))
    assert got == [("Art :fire:", "go :zombie: :pog:")]
