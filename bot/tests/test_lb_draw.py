"""lb_draw: every kind of panel becomes a picture, whatever the names look like."""

import io
import string

import pytest
from PIL import Image

import lb_boards
import lb_draw
import lb_store
from lb_help import NOW, filled


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    return filled(tmp_path_factory.mktemp("lb") / "lb.db")


def _panels(store):
    long = store.find_player("VeryLongLoginNameThatNeverSeemsToEnd")
    yield lb_boards.build_all(store, "week", now=NOW)
    yield lb_boards.build_board(store, "zombieKills", "month", mark=long, now=NOW)
    yield lb_boards.build_board(store, "zombieKills", "month", page=1, now=NOW)
    yield lb_boards.build_board(store, "reputation", "week", "f", now=NOW)
    for period in ("today", "all", "r20260101-20261225"):
        yield lb_boards.build_card(store, long, period, now=NOW)
    yield lb_boards.build_lives(store, long, NOW)
    yield lb_boards.build_weeks(store, long, NOW)
    yield lb_boards.build_winners(store, "2026-W51", NOW)


def test_every_panel_is_a_jpeg_of_the_same_width(store):
    for panel in _panels(store):
        picture = Image.open(io.BytesIO(lb_draw.render(panel)))
        assert picture.format == "JPEG" and picture.width == 1200 and 500 < picture.height < 1300, panel.title


def test_an_empty_board_and_one_row(tmp_path, store):
    empty = lb_store.Store(tmp_path / "empty.db")
    for panel in (lb_boards.build_all(empty, "week", now=NOW), lb_boards.build_board(empty, "eventsWon", now=NOW)):
        assert panel.empty and lb_draw.render(panel)
    one = lb_boards.build_board(store, "zombieKills", "month", now=NOW)
    one.rows = one.rows[:1]
    assert lb_draw.draw(one).height < 650


def _ink(image, box):
    """Pixels in `box` that differ from its most common colour."""
    part = image.crop(box)
    colours = part.getcolors(part.width * part.height)
    return part.width * part.height - max(n for n, _c in colours)


def test_long_texts_stay_in_their_place(store):
    panel = lb_boards.build_board(store, "zombieKills", "month", now=NOW)
    for row in panel.rows:
        row.name, row.sub, row.text = "W" * 200, "Wm" * 100, "9,999,999,999,999"
    image = lb_draw.draw(panel)
    for i in range(10):
        y = lb_draw._TOP + i * lb_draw._PITCH
        assert _ink(image, (426, y + 5, 438, y + 55)) == 0, "between the name and the faction"
        assert _ink(image, (623, y + 5, 638, y + 55)) == 0, "between the faction and the bar"
        assert _ink(image, (963, y + 5, 968, y + 55)) == 0, "between the bar and the figure"


def test_characters_the_fonts_do_not_have():
    said = lambda text: "".join(part for _f, part in lb_draw.drawable(text))  # noqa: E731
    assert said("Los Últimos 🔥, Kagawad") == "Los Últimos, Kagawad"
    assert said("ñandú_99") == "ñandú_99"
    assert said("Li 小明") == "Li ??"
    assert said("🔥🔥") == "" and said(string.printable.strip())
    assert len(lb_draw.drawable("Привет Ann")) >= 1


def test_avatars_and_broken_ones(store):
    picture = io.BytesIO()
    Image.new("RGB", (64, 64), (0, 255, 0)).save(picture, "PNG")
    panel = lb_boards.build_board(store, "zombieKills", "month", now=NOW)
    first = panel.rows[0].login
    y = lb_draw._TOP + 30
    assert lb_draw.draw(panel, {first: picture.getvalue()}).getpixel((lb_draw.M + 104, y)) == (0, 255, 0)
    assert lb_draw.draw(panel, {first: b"not a picture"}).tobytes() == lb_draw.draw(panel).tobytes()
