"""Jeeve's Drops commands through BLib2 Admin's Discord bridge (2026-12-01): every command is logged on the bot's
side (sent, reply, or no reply after the wait), the bridge's answer is waited for, and Discord shows the game's
reason when a command fails, not just "failed".

Run from bot/:  python -m pytest tests
"""

import asyncio
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import jeeves_drops as jd  # noqa: E402
import lua_bridge  # noqa: E402


def _bridge(monkeypatch, result, *, written=True, wait_seen=None):
    """discord_command over a fake file layer: the status file answers with `result` (None = never answers)."""
    monkeypatch.setattr(lua_bridge, "_lua_dir", "Lua")
    monkeypatch.setattr(lua_bridge, "DISCORD_RESULT_WAIT", 0.01)

    async def fake_write(command, by=None, by_id=None, **kw):
        if wait_seen is not None:
            wait_seen.append((command, by, by_id, kw))
        return (7, 1700000000) if written else None

    async def fake_status():
        if result is None:
            return {"bridge": {"results": {}}}
        r = dict(result, id=7, sent=1700000000)
        return {"bridge": {"results": {"r1": r}}}

    async def no_sleep(_s):
        return None

    monkeypatch.setattr(lua_bridge, "write_discord_command", fake_write)
    monkeypatch.setattr(lua_bridge, "read_discord_status", fake_status)
    monkeypatch.setattr(lua_bridge.asyncio, "sleep", no_sleep)


def test_discord_command_logs_sent_and_reply(monkeypatch, capsys):
    _bridge(monkeypatch, {"command": "airdrop", "ok": False, "code": "unknown_crate_type",
                          "message": "unknown crate type weapons"})
    out = asyncio.run(lua_bridge.discord_command("airdrop", by="Keym", by_id="42", crate="weapons"))
    assert out["result"]["code"] == "unknown_crate_type"
    log = capsys.readouterr().out
    assert "discord command sent" in log and "id=7" in log and "command=airdrop" in log and "by=Keym" in log
    assert "crate=weapons" in log
    assert "discord command reply" in log and "ok=False" in log and "code=unknown_crate_type" in log
    assert "unknown crate type weapons" in log


def test_discord_command_logs_no_reply(monkeypatch, capsys):
    _bridge(monkeypatch, None)
    out = asyncio.run(lua_bridge.discord_command("supplyevent", by="Keym"))
    assert out["sent"] and out["result"] is None
    log = capsys.readouterr().out
    assert "discord command no reply" in log and "id=7" in log and "command=supplyevent" in log


def test_discord_command_logs_write_failure(monkeypatch, capsys):
    _bridge(monkeypatch, None, written=False)
    out = asyncio.run(lua_bridge.discord_command("airdrop", by="Keym"))
    assert out["sent"] is False
    assert "discord command not sent" in capsys.readouterr().out


def test_log_values_are_one_line():
    """Text from Discord users goes into the log as one clipped line."""
    v = lua_bridge.log_value("a\nb\rc" + "x" * 500)
    assert "\n" not in v and "\r" not in v and len(v) <= 120


def test_drops_commands_wait_for_blib2s_answer_and_carry_who(monkeypatch):
    seen = []
    _bridge(monkeypatch, {"command": "airdrop", "ok": True, "code": "ok", "message": "air drop medical on Ann"},
            wait_seen=seen)

    async def yes():
        return True
    monkeypatch.setattr(lua_bridge, "uses_blib2", yes)
    out = asyncio.run(lua_bridge.airdrop("Ann", "medical", by="Keym", by_id="42"))
    assert out["bridge"] == "blib2" and out["result"]["ok"] is True
    assert seen[0] == ("airdrop", "Keym", "42", {"player": "Ann", "crate": "medical"})
    for fn, verb in ((lua_bridge.airdrop_status, "airdropstatus"), (lua_bridge.supply_event, "supplyevent"),
                     (lua_bridge.supply_event_status, "supplyeventstatus")):
        out = asyncio.run(fn(by="Keym", by_id="42"))
        assert out["sent"] and out["result"] is not None, verb
        assert seen[-1][0] == verb and seen[-1][1] == "Keym"


def test_drops_reply_texts():
    """What Discord shows for each outcome: the game's reason, the no-answer case, the SFTP case."""
    ok, text = jd.drops_reply({"sent": False, "result": None, "bridge": "blib2"})
    assert ok is False and "SFTP" in text
    ok, text = jd.drops_reply({"sent": True, "result": None, "bridge": "blib2"})
    assert ok is None and "No answer" in text
    ok, text = jd.drops_reply({"sent": True, "bridge": "blib2", "result": {
        "ok": False, "code": "player_excluded_admin", "message": "Ann is an admin, and Jeeve's Drops excludes admins"}})
    assert ok is False and "excludes admins" in text and "player_excluded_admin" in text
    ok, text = jd.drops_reply({"sent": True, "bridge": "blib2", "result": {
        "ok": False, "code": "unavailable", "message": "Jeeve's Drops is not on this server"}})
    assert ok is False and "not on this server" in text
    ok, text = jd.drops_reply({"sent": True, "bridge": "blib2", "result": {"ok": True, "code": "ok", "message": "done"}})
    assert ok is True and text == "done"
    # Jeeve's Integration never answers: written is all we know
    ok, text = jd.drops_reply({"sent": True, "result": None, "bridge": "jeeves"})
    assert ok is True


def test_drops_reply_text_is_not_markdown():
    """A player name or reason from the game can't format or ping in Discord."""
    _, text = jd.drops_reply({"sent": True, "bridge": "blib2", "result": {
        "ok": False, "code": "player_not_found", "message": "can't find **bo_b** @everyone"}})
    assert "**bo_b**" not in text and "@everyone" not in text


class _Followup:
    def __init__(self):
        self.sent = []

    async def send(self, *args, **kwargs):
        self.sent.append(kwargs)


def _interaction():
    async def defer(**_kw):
        return None
    return types.SimpleNamespace(
        user=types.SimpleNamespace(display_name="Keym", id=42),
        response=types.SimpleNamespace(defer=defer),
        followup=_Followup())


def _cmd(cog, name):
    return getattr(jd.JeevesDropsCog, name).callback


def test_airdrop_command_shows_the_reason(monkeypatch):
    async def refused(player, crate, by=None, by_id=None):
        assert by == "Keym" and by_id == "42"
        return {"sent": True, "bridge": "blib2", "result": {
            "ok": False, "code": "unknown_crate_type", "message": "unknown crate type weapons (valid: military)"}}
    monkeypatch.setattr(jd.lua_bridge, "airdrop", refused)
    cog = jd.JeevesDropsCog(types.SimpleNamespace())
    it = _interaction()
    asyncio.run(_cmd(cog, "cmd_airdrop")(cog, it, None, None))
    embed = it.followup.sent[0]["embed"]
    assert "unknown crate type weapons" in embed.description
    assert embed.colour == jd.discord.Colour.red()


def test_supply_event_command_shows_no_answer(monkeypatch):
    async def silent(by=None, by_id=None):
        return {"sent": True, "bridge": "blib2", "result": None}
    monkeypatch.setattr(jd.lua_bridge, "supply_event", silent)
    cog = jd.JeevesDropsCog(types.SimpleNamespace())
    it = _interaction()
    asyncio.run(_cmd(cog, "cmd_supply_event")(cog, it))
    embed = it.followup.sent[0]["embed"]
    assert "No answer" in embed.description
    assert "Triggered" not in (embed.title or "")


def test_status_command_shows_the_reason(monkeypatch):
    async def missing(by=None, by_id=None):
        return {"sent": True, "bridge": "blib2", "result": {
            "ok": False, "code": "missing_function", "message": "Jeeve's Drops is on but has no JeevesCommandServer.onAirdropStatus"}}
    monkeypatch.setattr(jd.lua_bridge, "airdrop_status", missing)
    cog = jd.JeevesDropsCog(types.SimpleNamespace())
    it = _interaction()
    asyncio.run(_cmd(cog, "cmd_airdropstatus")(cog, it))
    embed = it.followup.sent[0]["embed"]
    assert "onAirdropStatus" in embed.description
