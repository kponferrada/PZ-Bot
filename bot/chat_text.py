"""chat_text.py — chat lines between the game's words and Discord's.

Game -> Discord: `render` reads a line the way BLib2 Client's chat does
(`ChatModel.plain` and `ChatModel.words` in blib2-client; the sample
`tests/fixtures/chat_words.json` is written by the real Lua) and writes it as
Discord markdown. Only what is made here (emojis, item names, map links) is
markup; every character a player typed is escaped.

Discord -> game: `from_discord` turns emojis into the `:code:` the game draws,
or a readable `:name:`.
"""
from __future__ import annotations

import re
import unicodedata
from typing import NamedTuple

import chat_emoji
import item_catalog

MAX_MESSAGE = 2000           # Discord's limit on a message
MAP_MAX = 30000              # ChatModel.MAP_MAX
MAP_URL = "https://map.projectzomboid.com/#{x}x{y}"
LINK_NAME_MAX = 48           # ChatModel.LINK_NAME_MAX, bytes


class Word(NamedTuple):
    kind: str                # text | emoji | sticker | item | map
    text: str                # the words, or the emoji's code
    glue: bool = False       # no space before it
    place: tuple[int, int] | None = None
    item: str = ""           # the item's id


# ---- the game's reading of a line (keep in step with ChatModel.lua) ----------

def plain(s: str) -> str:
    """ChatModel.plain: rich-text tags out, spaces tidied ("I <3 you" stays)."""
    s = s.replace("<LINE>", " ")
    s = re.sub(r"<[A-Z][A-Za-z]*:[^>]*>", "", s)
    s = re.sub(r"<[A-Z][A-Z]+>", "", s)
    s = re.sub(r"[\x00-\x1f]", " ", s)
    return re.sub(r" +", " ", s).strip(" ")


def _emoji_of(word: str) -> str | None:
    m = re.fullmatch(r":(\w+):", word, re.ASCII)
    if m and m.group(1) in chat_emoji.GLYPHS:
        return m.group(1)
    code = chat_emoji.EMOTICONS.get(word)
    return code if code in chat_emoji.GLYPHS else None


def _clean_name(raw: str | None) -> str | None:
    """A name off an item link: "_" is a space, %XX a byte."""
    if not raw:
        return None
    s = raw.replace("_", " ").encode("utf-8")
    s = re.sub(rb"%([0-9A-Fa-f]{2})", lambda m: bytes([int(m.group(1), 16)]), s)
    s = re.sub(rb"[<>\x00-\x20\x7f]+", b" ", s).strip(b" ")
    return s[:LINK_NAME_MAX].decode("utf-8", "ignore").strip(" ") or None


_ITEM_RE = re.compile(r"\[item:([^\]]+)\](.*)", re.DOTALL)
_MAP_RE = re.compile(r"\[map:([0-9]+),([0-9]+)\](.*)", re.DOTALL)
_MAP_URL_RE = re.compile(r"https?://map\.projectzomboid\.com/?[#?]([0-9]+)x([0-9]+)\S*")
_STICKER_RE = re.compile(r"\[sticker:(\w+)\]", re.ASCII)


def _link(word: str, names) -> tuple[Word, str] | None:
    m = _STICKER_RE.fullmatch(word)
    if m and m.group(1) in chat_emoji.STICKERS and m.group(1) in chat_emoji.GLYPHS:
        return Word("sticker", m.group(1)), ""
    code = _emoji_of(word)
    if code:
        return Word("emoji", code), ""
    m = _ITEM_RE.fullmatch(word)
    if m:
        full, _, raw = m.group(1).partition("|")
        if len(full) > 80 or not re.fullmatch(r"\w+\.[\w-]+", full, re.ASCII):
            return None
        own, given = names(full), _clean_name(raw)
        if own is None:                  # not an item of this server
            return None
        return Word("item", f"{own} ({given})" if given and given != own else own, item=full), m.group(2)
    m = _MAP_RE.fullmatch(word)
    rest = m.group(3) if m else ""
    m = m or _MAP_URL_RE.fullmatch(word)
    if m:
        x, y = int(m.group(1)), int(m.group(2))
        if x <= MAP_MAX and y <= MAP_MAX:
            return Word("map", f"Map {x}, {y}", place=(x, y)), rest
    return None


def words(text: str, names=item_catalog.name) -> list[Word]:
    """ChatModel.words. names: item id -> its name, None for no such item."""
    s = re.sub(r"(\[item:[^\]]+\])", r" \1 ", text)
    s = re.sub(r"(\[map:[0-9]+,[0-9]+\])", r" \1 ", s)
    s = re.sub(r"(\[sticker:\w+\])", r" \1 ", s, flags=re.ASCII)
    s = re.sub(r":\w+:", lambda m: f" {m[0]} " if _emoji_of(m[0]) else m[0], s, flags=re.ASCII)
    out: list[Word] = []
    for w in re.findall(r"[^ \t\n\r\f\v]+", s):
        link = _link(w, names)
        if link:
            out.append(link[0])
            if link[1]:
                out.append(Word("text", link[1], True))
        else:
            glue = bool(out) and out[-1].kind in ("item", "map", "emoji") and re.fullmatch(r"[,.!?;:)]+", w) is not None
            out.append(Word("text", w, glue))
    return out


def items(text: str) -> list[str]:
    """The ids of the items a game line links."""
    return [w.item for w in words(plain(text)) if w.kind == "item"]


# ---- Discord markdown --------------------------------------------------------

_URL_RE = re.compile(r"https?://[^\s<>]+")


def _escape(s: str) -> str:
    s = re.sub(r"([\\*_~|`\[\]<>#])", r"\\\1", s)
    # ":skull:" the game shows as words stays words; "12:30:45" needs nothing
    return re.sub(r":(?=[\w+-]*[A-Za-z][\w+-]*:)", r"\\:", s)


def escape(s: str) -> str:
    """Player text as plain text in Discord. Web addresses stay as typed: with
    every "[" escaped they can't become the hidden half of a masked link."""
    out, pos = [], 0
    for m in _URL_RE.finditer(s):
        out += [_escape(s[pos:m.start()]), m.group(0)]
        pos = m.end()
    return "".join(out) + _escape(s[pos:])


def _line_start(s: str) -> str:
    """"- x", "+ x" and "1. x" are lists at the start of a line."""
    return re.sub(r"^([-+]|[0-9]+(?=\.))(\.?)", lambda m: (m[1] + "\\" + m[2]) if m[2] else "\\" + m[1], s)


def _length(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


def _pieces(author: str, ws: list[Word], mood: str | None, plain_emoji: bool) -> list[str]:
    def em(code):
        return chat_emoji.markup(code, plain_emoji)

    out = [(em(mood) + " " if mood in chat_emoji.GLYPHS else "") + f"**{_escape(author) or '?'}:**"]
    fresh = False            # at the start of a line
    for w in ws:
        if w.kind == "sticker":
            out.append(("" if fresh else "\n") + f"# {em(w.text)}\n")   # a heading: drawn larger
            fresh = True
            continue
        if w.kind == "emoji":
            s = em(w.text)
        elif w.kind == "item":
            icon = "" if plain_emoji else item_catalog.icon(w.item)     # before the name, as in game
            s = f"{icon} **{_escape(w.text)}**".lstrip()
        elif w.kind == "map":
            s = f"[{w.text}](<{MAP_URL.format(x=w.place[0], y=w.place[1])}>)"
        else:
            s = escape(w.text)
            if fresh:
                s = _line_start(s)
        out.append(s if fresh or w.glue else " " + s)
        fresh = False
    return out


def render(author: str, text: str, mood: str | None = None, names=item_catalog.name) -> str:
    """A game chat line as a Discord message: mood, name, words."""
    ws = words(plain(text), names)
    for plain_emoji in (False, True):
        out = _pieces(author, ws, mood, plain_emoji)
        msg = "".join(out).rstrip("\n")
        if _length(msg) <= MAX_MESSAGE:
            return msg
    msg = ""
    for s in out:
        room = MAX_MESSAGE - 4 - _length(msg)
        if _length(s) > room:
            if not (s.startswith(" **") or "](<" in s):      # a player's word: as much as fits
                s = s[:room // 2]
                msg += s[:-1] if (len(s) - len(s.rstrip("\\"))) % 2 else s
            break
        msg += s
    return msg.rstrip("\n") + " ..."


# ---- Discord -> game ---------------------------------------------------------

_VS = "\ufe0f"
_ZWJ = "\u200d"
_SKIN = "\U0001f3fb-\U0001f3ff"
_FLAG = "\U0001f1e6-\U0001f1ff"
_BASE = ("[\u231a\u231b\u23e9-\u23fa\u2600-\u27bf\u2b05-\u2b07\u2b1b\u2b1c\u2b50\u2b55\u3030\u303d\u3297\u3299"
         "\U0001f000-\U0001f1e5\U0001f200-\U0001f3fa\U0001f400-\U0001faff]")
_ONE = f"(?:{_BASE}|[\u203c\u2049\u2122\u2139\u2190-\u21ff\u2934\u2935\u00a9\u00ae]{_VS})[{_VS}{_SKIN}]*"
_EMOJI_RE = re.compile(
    f"(?P<flag>[{_FLAG}]{{2}})|(?P<key>[0-9#*]){_VS}?\u20e3|(?P<em>{_ONE}(?:{_ZWJ}(?:{_ONE}|[\u2640\u2642]{_VS}?))*)")
_CUSTOM_RE = re.compile(r"<a?:(\w+):[0-9]+>")
_DROP_RE = re.compile(f"[{_VS}{_SKIN}]")
_GENDER_RE = re.compile(f"{_ZWJ}[\u2640\u2642]")


def _bare(s: str) -> str:
    return _DROP_RE.sub("", s)


_BY_GLYPH = {_bare(g): code for code, g in chat_emoji.GLYPHS.items() if g}


def _emoji_word(m: re.Match) -> str:
    if m.group("key"):
        return m.group("key")
    if m.group("flag"):
        return ":flag_" + "".join(chr(ord(c) - 0x1F1E6 + ord("a")) for c in m.group("flag")) + ":"
    seq = _bare(m.group("em"))
    code = _BY_GLYPH.get(seq) or _BY_GLYPH.get(_GENDER_RE.sub("", seq))
    if code:
        return f":{code}:"
    parts = [unicodedata.name(c, "") for c in _GENDER_RE.sub("", seq) if c != _ZWJ]
    name = re.sub(r"[^a-z0-9]+", "_", " ".join(p for p in parts[:3] if p).lower()).strip("_")
    return f":{name or 'emoji'}:"


def from_discord(text: str) -> str:
    """Discord text as the game can show it (one line, no pictures of its own)."""
    def custom(m):
        name = m.group(1)
        return f":{chat_emoji.code_of(name) or name}:"

    # the game removes "<" and ">", so "<3" would arrive as "3"
    s = re.sub(r"(?<!\S)</?3(?!\S)", lambda m: f":{chat_emoji.EMOTICONS[m[0]]}:", text)
    s = _EMOJI_RE.sub(_emoji_word, _CUSTOM_RE.sub(custom, s))
    s = re.sub(r"(:\w+:)(?=:\w+:)", r"\1 ", s)       # two in a row: a space between
    return re.sub(r"\s+", " ", s.replace(_VS, "").replace(_ZWJ, "")).strip()


def clip(s: str, n: int) -> str:
    """At most n bytes of UTF-8 (the game counts bytes), never half an emoji code."""
    raw = s.encode("utf-8")
    if len(raw) <= n:
        return s
    cut = raw[:n].decode("utf-8", "ignore")
    m = re.search(r":\w+$", cut)
    if m and re.match(r":\w+:", s[m.start():]):
        cut = cut[:m.start()]
    return cut.rstrip()
