"""lb_files: BLib2's sample files go in whole, and nothing half, wrong or older ever does."""

import json

import pytest

import lb_files
import lb_store
from lb_help import copy_all, filled, reindex, samples


@pytest.fixture
def store(tmp_path):
    return lb_store.Store(tmp_path / "lb.db")


def _kills(store, login="juan\\dela"):
    return store.total(store.find_player(login), "zombieKills")


def test_the_samples_go_in(store):
    files = samples()
    todo = copy_all(store, files)
    assert len(todo.fetch) == 14 and todo.fetch[0] == "players.json"
    assert _kills(store) == 1702
    assert store.total(store.find_player("zed"), "deaths") == 9, "`all` when it differs from the season"
    assert store.get("deaths_at") == 1798182896
    assert store.get("written") == 1798182900
    assert len(store.logins()) == 12
    assert store.week_ids("barangaytales2.reputation") == ["2026-W51", "2026-W50"]


def test_only_new_revisions_are_fetched(store):
    files = samples()
    copy_all(store, files)
    assert lb_files.plan(store, files["index.json"]).fetch == []
    later = reindex(files, sequence=413, revisions={"totals.json": 91})
    assert lb_files.plan(store, later["index.json"]).fetch == ["totals.json"]


def test_a_half_written_file_is_tried_again(store):
    files = samples()
    todo = lb_files.plan(store, files["index.json"])
    with pytest.raises(lb_files.BadFile):
        lb_files.copy(store, todo.index, "totals.json", files["totals.json"][:-200])
    lb_files.finish(store, todo.index, False)
    assert store.get("written") is None and "totals.json" not in store.files()
    assert "totals.json" in lb_files.plan(store, files["index.json"]).fetch
    copy_all(store, files)
    assert _kills(store) == 1702


def test_a_half_written_index_changes_nothing(store):
    with pytest.raises(lb_files.BadFile):
        lb_files.plan(store, samples()["index.json"][:300])
    assert store.get("season") is None


def test_a_wrong_checksum_is_refused(store):
    files = samples()
    todo = lb_files.plan(store, files["index.json"])
    wrong = files["totals.json"].replace(b"1702", b"9702")
    assert len(wrong) == len(files["totals.json"])
    with pytest.raises(lb_files.BadFile):
        lb_files.copy(store, todo.index, "totals.json", wrong)


def test_a_bad_line_takes_the_whole_file_back(store):
    files = samples()
    copy_all(store, files)
    doc = json.loads(files["totals.json"])
    doc["players"]["user:juan\\dela"]["season"][-1] = 5
    doc["players"]["user:a"]["season"].pop()          # one figure short, after the change above
    files = reindex({**files, "totals.json": json.dumps(doc).encode()}, sequence=413, revisions={"totals.json": 91})
    todo = lb_files.plan(store, files["index.json"])
    with pytest.raises(lb_files.BadFile):
        lb_files.copy(store, todo.index, "totals.json", files["totals.json"])
    assert _kills(store) == 1702 and store.files()["totals.json"][1] == 90


@pytest.mark.parametrize("change", [
    {"sequence": 400}, {"startedAt": 1764547269999}, {"sequence": 413, "revisions": {"totals.json": 12}}])
def test_a_restored_backup_stops_the_copying(store, change):
    files = samples()
    copy_all(store, files)
    back = reindex(files, **change)
    todo = lb_files.plan(store, back["index.json"])
    assert todo.stop == "backup" and todo.fetch == []
    lb_files.accept(store, todo.index)                 # staff agree
    assert len(copy_all(store, back).fetch) == 14
    assert _kills(store) == 1702


def _new_season():
    files = {n: d.replace(b"w-1764547200000-4821", b"w-1798000000000-1111") for n, d in samples().items()}
    return reindex(files, sequence=1, startedAt=1798000000000)


def test_a_new_season_stops_until_staff_agree(store):
    copy_all(store, samples())
    files = _new_season()
    assert lb_files.plan(store, files["index.json"]).stop == "season"
    old = store.season()[1]
    store.set("expect_season", True)                    # what /seasonreset does
    assert copy_all(store, files).stop == ""
    assert store.season()[1] != old and store.get("expect_season") is None
    rows = store._rows("SELECT COUNT(*) FROM days WHERE season = ?", (old,))
    assert rows[0][0] > 0, "the old season stays"


def test_another_format_is_not_read(store):
    files = samples()
    with pytest.raises(lb_files.OtherFormat):
        lb_files.plan(store, files["index.json"].replace(b'"format":1', b'"format":2', 1))


def test_names_in_the_index_never_become_paths(store):
    index = json.loads(samples()["index.json"])
    entry = dict(index["files"]["totals.json"])
    index["files"].update({"../../../etc/passwd": entry, "day-2026-12-01.json/../x": entry, "later.json": entry})
    assert set(lb_files.read_index(json.dumps(index).encode())["files"]) == set(samples()) - {"index.json"}


def test_reading_the_same_files_twice_changes_no_figure(tmp_path):
    store = filled(tmp_path / "lb.db")
    before = store.values("p", "season")
    store.forget_files()
    copy_all(store, samples())
    assert store.values("p", "season") == before
