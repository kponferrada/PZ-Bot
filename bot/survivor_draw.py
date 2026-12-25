"""survivor_draw.py: ask the drawing process (`scripts/survivor_worker.py`) for a picture, without waiting on it.

One process, one picture at a time; the others wait their turn, cards before the studio. It starts at the first
request and is stopped after ten quiet minutes, so its memory is free again. A picture that takes too long, a crash or
missing numpy gives `NotDrawn`: the caller then shows something else.
"""

from __future__ import annotations

import asyncio
import importlib.util
import itertools
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

BOT = Path(__file__).resolve().parent
SCRIPT = BOT / "scripts" / "survivor_worker.py"
CACHE = BOT / "survivor_cache"
IDLE = 600
LONGEST = 60                    # seconds for one picture before the process is taken for stuck
MOST_WAITING = 24
_ENV = {"PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TEMP", "TMP", "MALLOC_ARENA_MAX", "VIRTUAL_ENV", "PYTHONPATH",
        "SYSTEMROOT", "WINDIR", "APPDATA", "LOCALAPPDATA", "USERPROFILE"}
CARDS, STUDIO = 0, 1            # who goes first


class NotDrawn(Exception):
    """No picture. `str()` is for the log."""


class Refused(NotDrawn):
    """The request itself is wrong; the text can be shown."""


def folders(text: str) -> list:
    """SURVIVOR_ART_DIRS: folders with ";" between them, mods before the game."""
    return [p.strip() for p in (text or "").split(";") if p.strip()]


class Drawer:
    def __init__(self, art: Optional[list] = None, cache=CACHE, idle: float = IDLE):
        self.art, self.cache, self.idle = art or [], str(cache), idle
        self._process = None
        self._waiting: list = []           # [(priority, number, future)]: whose turn is next
        self._busy = False
        self._ids = itertools.count(1)
        self._stop: Optional[asyncio.TimerHandle] = None

    @staticmethod
    def possible() -> bool:
        return importlib.util.find_spec("numpy") is not None

    # ---- whose turn it is ---------------------------------------------------------

    async def _turn(self, priority: int) -> None:
        if not self._busy:
            self._busy = True
            return
        if len(self._waiting) >= MOST_WAITING:
            raise NotDrawn("too many pictures are waiting")
        mine = (priority, next(self._ids), asyncio.get_running_loop().create_future())
        self._waiting.append(mine)
        try:
            await mine[2]
        except asyncio.CancelledError:
            if mine in self._waiting:
                self._waiting.remove(mine)
            elif mine[2].done() and not mine[2].cancelled():
                self._next()                                  # it was our turn already
            raise

    def _next(self) -> None:
        while self._waiting:
            first = min(self._waiting, key=lambda w: w[:2])
            self._waiting.remove(first)
            if not first[2].done():
                first[2].set_result(None)
                return
        self._busy = False

    # ---- the process ----------------------------------------------------------------

    async def _start(self) -> None:
        if self._process is not None and self._process.returncode is None:
            return
        if not self.possible():
            raise NotDrawn("numpy is not installed")
        env = {k: v for k, v in os.environ.items() if k.upper() in _ENV}      # none of the bot's settings and keys
        env["PYTHONIOENCODING"] = "utf-8"
        extra = {"creationflags": subprocess.BELOW_NORMAL_PRIORITY_CLASS} if os.name == "nt" else {}
        self._process = await asyncio.create_subprocess_exec(
            sys.executable, str(SCRIPT), self.cache, *self.art, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, limit=1 << 20, env=env, **extra)

    async def _ask(self, request: dict) -> tuple:
        await self._start()
        p = self._process
        p.stdin.write(json.dumps(request).encode() + b"\n")
        await p.stdin.drain()
        line = await p.stdout.readline()
        if not line:
            raise NotDrawn("the drawing process ended")
        head = json.loads(line)
        data = await p.stdout.readexactly(head["size"])
        if head.get("id") != request["id"]:
            raise NotDrawn("an answer to another request")
        return head, data

    async def ask(self, do: str, priority: int = CARDS, longest: float = LONGEST, **what) -> tuple:
        """-> (header, bytes). NotDrawn when there is no picture."""
        await self._turn(priority)
        clean = False
        try:
            if self._stop is not None:
                self._stop.cancel()
                self._stop = None
            head, data = await asyncio.wait_for(self._ask({**what, "do": do, "id": next(self._ids)}), longest)
            clean = True
        except asyncio.TimeoutError:
            raise NotDrawn(f"{do}: nothing after {longest:.0f} s") from None
        except (OSError, ValueError, KeyError, asyncio.IncompleteReadError) as e:
            raise NotDrawn(f"{do}: {type(e).__name__}: {e}") from None
        finally:
            if not clean:                                     # half an answer may be in the pipe: start anew
                self._kill()
            else:
                self._stop = asyncio.get_running_loop().call_later(self.idle, self._quiet)
            self._next()
        if not head.get("ok"):
            raise Refused(head["refused"]) if head.get("refused") else NotDrawn(f"{do}: {head.get('error')}")
        return head, data

    def _quiet(self) -> None:
        self._stop = None
        if not self._busy:
            self._kill()

    def _kill(self) -> None:
        p, self._process = self._process, None
        if p is not None and p.returncode is None:
            try:
                p.kill()
            except ProcessLookupError:
                pass

    def close(self) -> None:
        if self._stop is not None:
            self._stop.cancel()
            self._stop = None
        self._kill()
