"""lb_boards: what the panels say, against BLib2's sample files."""

import json
import re

import pytest

import lb_boards
import lb_periods
import lb_store
from lb_help import NOW, STEAM, VIEW, WRITTEN, copy_all, filled, samples

P, F = lb_store.PLAYERS, lb_store.FACTIONS


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    return filled(tmp_path_factory.mktemp("lb") / "lb.db")


@pytest.fixture
def empty(tmp_path):
    return lb_store.Store(tmp_path / "empty.db")


def _every_panel(store):
    for pid in (*lb_periods.NAMED, "r20261216-20261225", "w2026-W50", "w2026-W40"):
        for page in range(2):
            yield lb_boards.build_all(store, pid, page, NOW)
        for board in (*lb_boards.BOARDS, *lb_boards.npc_groups(store)):
            for kind in (P, F):
                yield lb_boards.build_board(store, board, pid, kind, now=NOW)
        for who in store.people():
            for page in range(2):
                yield lb_boards.build_card(store, who, pid, page=page, now=NOW)
    for who in store.people():
        yield lb_boards.build_lives(store, who, NOW)
        yield lb_boards.build_weeks(store, who, NOW)
    yield lb_boards.build_winners(store, "2026-W51", NOW)


def test_no_panel_shows_a_key_a_steam_id_or_a_victim(store):
    n = 0
    for panel in _every_panel(store):
        if panel is None:
            continue
        n += 1
        text = "\n".join(lb_boards.text_lines(panel)) + lb_boards.alt_text(panel) + repr(panel)
        assert STEAM not in text and "user:" not in text and "faction:" not in text and "steam:" not in text
        assert not re.search(r"money|victim", text, re.IGNORECASE)
        assert len(lb_boards.alt_text(panel)) <= 256
    assert n > 400


def test_a_steam_id_as_a_name_is_not_shown():
    assert lb_boards.shown(STEAM) == "A survivor"
    assert lb_boards.shown("user:bob", "bob") == "bob"
    assert lb_boards.shown(None, "", kind=F) == "A former faction"
    assert lb_boards.clean("a\nb\u202ec") == "a b c"


def test_this_week_is_bt2s_ranking(store):
    panel = lb_boards.build_board(store, "reputation", "week", P, now=NOW)
    assert [(r.place, r.name, r.value) for r in panel.rows][:3] == [
        (1, "tess", 2100), (2, "Tess", 2050), (3, "juan\\dela", 1800)]
    assert panel.right == "so far, 5 players" and panel.left == "This week: 21 to 25 Dec 2026"
    factions = lb_boards.build_board(store, "reputation", "week", F, now=NOW)
    assert (factions.rows[0].name, factions.rows[0].sub) == ("Kapit-Bahay", "3 members")


def test_a_ranking_of_another_week_is_not_this_week(tmp_path):
    store = filled(tmp_path / "lb.db")
    store.set(lb_boards.VIEW, {**VIEW, "week": "2026-W51"})
    panel = lb_boards.build_board(store, "reputation", "week", P, now=NOW)
    assert panel.rows[0].value != 2100 and panel.rows


def test_a_closed_week_is_bt2s_final_list(store):
    for pid in ("lastWeek", "w2026-W51"):
        panel = lb_boards.build_board(store, "reputation", pid, P, now=NOW)
        assert [(r.name, r.value, r.sub) for r in panel.rows][:2] == [
            ("tess", 4066, "Alamat ng Barangay"), ("Tess", 3816, "Bayani ng Barangay")]
        assert panel.right == "final, 11 players" and panel.pages == 2
    missing = lb_boards.build_board(store, "reputation", "w2026-W40", P, now=NOW)
    assert not missing.rows and "not kept" in missing.empty


def test_sums_of_days_and_the_totals(store):
    today = lb_boards.build_board(store, "zombieKills", "today", P, now=NOW)
    assert [(r.name, r.text) for r in today.rows][:2] == [("juan\\dela", "317"), ("mang_kanor", "281")]
    season = lb_boards.build_board(store, "zombieKills", "season", P, now=NOW)
    assert (season.rows[0].text, season.right) == ("1,702", "12 players")
    assert lb_boards.build_board(store, "deaths", "all", P, now=NOW).rows[0].name == "zed"


def test_the_days_add_up_to_the_files(store):
    want = {}
    for name, data in samples().items():
        if name.startswith("day-"):
            doc = json.loads(data)
            if "zombieKills" in doc["playerStats"]:
                i = doc["playerStats"].index("zombieKills")
                for key, line in doc["players"].items():
                    want[key] = want.get(key, 0) + line[i]
    people = store.people()
    got = store.values(P, "days", lb_periods.date_of("2026-12-16"), lb_periods.date_of("2026-12-25"))["zombieKills"]
    assert {people[w]["key"]: v for w, v in got} == {k: v for k, v in want.items() if v}


def test_factions_only_where_there_is_such_a_board(store):
    assert lb_boards.build_board(store, "zombieKills", "today", F, now=NOW).title == "Faction Zombie kills"
    assert lb_boards.build_board(store, "deaths", "today", F, now=NOW).title == "Deaths"


def test_deeds_come_from_the_export(store):
    assert [(r.name, r.text) for r in lb_boards.build_board(store, "deeds", "week", P, now=NOW).rows] == [
        ("tess", "31"), ("bob", "12")]
    assert lb_boards.build_board(store, "deeds", "all", F, now=NOW).rows[0].name == "Kapit-Bahay"


def test_npc_groups(store):
    groups = lb_boards.npc_groups(store)
    assert set(groups.values()) >= {"Bandits", "Pulang Araw", "Hostile NPCs", "Friendly NPCs", "Neutral NPCs"}
    bandits = next(k for k, v in groups.items() if v == "Bandits")
    panel = lb_boards.build_board(store, bandits, "season", P, now=NOW)
    assert (panel.title, panel.rows[0].text) == ("Bandits kills", "27")
    assert lb_boards.board_of(store, "npc#99999") is None


def test_the_player_card(store):
    who = store.find_player("tess")
    panel = lb_boards.build_card(store, who, "month", now=NOW)
    assert panel.title == "tess" and len(panel.cells) == 12 and len(panel.bars) == 25
    assert panel.right == "Alamat ng Barangay", "last week's title"
    cells = {c.label: c for c in panel.cells}
    assert cells["Favourite weapon"].text == "None yet"
    # the card and the board agree
    for board in ("zombieKills", "deaths", "pvpKills"):
        place = lb_boards.place_of(store, who, board, "month", NOW)
        assert cells[lb_boards.BOARDS[board].cell].place == place
    assert lb_boards.build_card(store, 9999, now=NOW) is None
    faction = next(w for w, p in store.people().items() if p["kind"] == F)
    assert lb_boards.build_card(store, faction, now=NOW) is None


def test_my_place(store):
    who = store.find_player("Ann")
    assert lb_boards.page_of(store, who, "reputation", "lastWeek", NOW) == 1
    assert lb_boards.page_of(store, who, "reputation", "week", NOW) is None


def test_days_from_before_the_store_are_named(store):
    note = lb_boards.build_board(store, "zombieKills", "month", P, now=NOW).note
    assert note == "Days are kept since 16 Dec 2026."
    assert lb_boards.build_board(store, "zombieKills", "today", P, now=NOW).note == ""
    assert "still being added" in lb_boards.build_board(store, "npcKills", "season", P, now=NOW).note


def test_old_files_say_so(store):
    assert not lb_boards.build_all(store, "week", now=NOW).old
    late = lb_boards.build_all(store, "week", now=WRITTEN + 3 * 3600)
    assert late.old and "nothing newer" in late.as_of


def test_winners(store):
    panel = lb_boards.build_winners(store, "2026-W51", NOW)
    (_, players), (_, factions) = panel.sections
    assert [r.place for r in players] == [1, 2, 3, 4, 5] and len(factions) == 3
    assert players[0].sub == "Alamat ng Barangay"
    assert lb_boards.build_winners(store, "2026-W40", NOW) is None


def test_an_empty_store(empty):
    assert lb_boards.build_all(empty, "week", now=NOW).empty
    for board in lb_boards.BOARDS:
        for pid in ("today", "week", "season", "all"):
            panel = lb_boards.build_board(empty, board, pid, now=NOW)
            assert panel.empty == "No numbers from the server yet." and not panel.rows and panel.as_of == ""


def test_figures():
    fmt = lb_boards.fmt
    assert [fmt("s", v) for v in (0, 59, 3600, 5400, 345600)] == ["0 min", "0 min", "1 h", "1.5 h", "96 h"]
    assert [fmt("m", v) for v in (12.7, 999, 1500, 402000)] == ["12 m", "999 m", "1.5 km", "402 km"]
    assert [fmt("d", v) for v in (1, 1.04, 88)] == ["1 day", "1.0 days", "88 days"]
    assert fmt("RP", 4310) == "4,310 RP" and fmt("n", None) == "0"


def test_the_text_version_lists_every_row(store):
    panel = lb_boards.build_board(store, "zombieKills", "season", P, now=NOW)
    lines = lb_boards.text_lines(panel)
    assert sum(1 for line in lines if re.match(r"\d+\. ", line)) == 10
