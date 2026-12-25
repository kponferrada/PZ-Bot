"""The survivor card templates: whatever the game's record holds or lacks, a whole card comes out."""

import copy
import os
import sys

import pytest

pytest.importorskip("numpy")
BOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [BOT, os.path.join(BOT, "scripts", "survivor_cards")]

import draft_cards  # noqa: E402
import templates as T  # noqa: E402
from PIL import Image  # noqa: E402

SIZES = {"memorial": (1600, 1000), "milestone": (1500, 400), "id": (1500, 1000), "resident": (1700, 1330), "board": (1600, 1770), "treasury": (1700, 1250)}
LEAST = {"board": {"boards": {}}, "treasury": {"top": [], "spread": [0] * 6, "wallets": 0}, "milestone": {"name": "Al", "did": "joined us"}}


@pytest.fixture(scope="module")
def full():
    return draft_cards.samples()


@pytest.mark.parametrize("card", SIZES)
def test_full_record_and_a_figure(card, full):
    d = copy.deepcopy(full[card])
    figure = Image.new("RGBA", (300, 700), (0, 0, 0, 0))
    figure.paste((120, 60, 40, 255), (80, 40, 220, 680))
    im = T.draw(card, d, {k: figure for k in d.pop("shots")})
    assert (im.size, im.mode) == (SIZES[card], "RGB")


@pytest.mark.parametrize("card", SIZES)
def test_nearly_empty_record_without_pictures(card):
    assert T.draw(card, LEAST.get(card, {"name": "Al"})).size == SIZES[card]


def test_an_empty_render_leaves_an_empty_print(full):
    clear = Image.new("RGBA", (300, 300), (0, 0, 0, 0))
    for card in ("memorial", "resident", "id"):
        T.draw(card, {**full[card], "shots": None}, dict.fromkeys(T.SHOTS, clear))


def test_long_text_shrinks_then_is_cut_and_stays_inside():
    s = T.Sheet(Image.new("RGB", (900, 100), "white"))
    for text in ("Al", "Maximiliano Dela Cruz-Santos III", "W" * 200):
        assert s.text(10, 50, text, 60, max_w=300) <= 300


def test_words():
    assert [T.nth(n) for n in (1, 2, 3, 4, 11, 12, 13, 21, 22, 101, 111)] == \
        ["1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd", "101st", "111th"]
    assert (T.span(0), T.span(1), T.span(24), T.span(582)) == ("less than an hour", "1 hour", "1 day", "24 days and 6 hours")
    assert (T.money(None), T.money(0), T.money(1234567)) == ("hidden", "$0", "$1,234,567")
    assert T.lines([]) == [] and T.lines(["A", "B"]) == ["a, b"]
    assert all(not row.startswith(",") for row in T.lines([f"trait {i}" for i in range(20)]))


def test_a_private_wallet_is_never_shown(full):
    seen = []
    old = T.Sheet.text
    T.Sheet.text = lambda self, x, y, text, *a, **k: (seen.append(str(text)), old(self, x, y, text, *a, **k))[1]
    try:
        T.draw("resident", {**full["resident"], "wallet": None})
    finally:
        T.Sheet.text = old
    assert "hidden" in seen and not [t for t in seen if "$" in t]


def test_sample_treasury_adds_up(full):
    d = full["treasury"]
    assert sum(d["spread"]) == d["wallets"] == 312 and d["me"]["wallet"] == full["resident"]["wallet"]
