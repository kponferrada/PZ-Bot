"""survivor_web.py: the survivor studio inside Discord (/studio).

The bot serves the page in `scripts/studio_page` on STUDIO_PORT (0 = off); a tunnel or reverse proxy gives it an HTTPS
address. `/studio` opens it in one of two ways:

  STUDIO_ACTIVITY=true   as a Discord Activity, in Discord itself, also on a phone. The page asks Discord for a code,
                         the bot trades it for the player's Discord id and asks Discord whether that person really is
                         in this Activity on this server.
  otherwise              a private button with a link that works once, for ten minutes (STUDIO_PUBLIC_URL)

Either way only members of the server get in. What a browser says about itself is never believed. Pictures are drawn by
the same process as the cards, which go first. Designs are kept per Discord member in survivors.db.
"""

from __future__ import annotations

import asyncio
import gzip
import io
import json
import re
import secrets
import time
from pathlib import Path
from typing import Optional

import aiohttp
import discord
from aiohttp import web
from discord import app_commands
from discord.ext import commands

import survivor_draw
from survivor_records import DESIGN

PAGE = Path(__file__).resolve().parent / "scripts" / "studio_page"
FONTS = Path(__file__).resolve().parent / "assets" / "fonts"
FILES = {"/": (PAGE / "index.html", "text/html"), "/studio.css": (PAGE / "studio.css", "text/css"),
         "/studio.js": (PAGE / "studio.js", "text/javascript"),
         "/oswald.ttf": (FONTS / "Oswald.ttf", "font/ttf"), "/slab.ttf": (FONTS / "RobotoSlab-Bold.ttf", "font/ttf")}
HEADERS = {
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "strict-origin-when-cross-origin",
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; connect-src 'self'; "
                               "img-src 'self' blob:; base-uri 'none'; form-action 'none'; frame-ancestors https://discord.com "
                               "https://ptb.discord.com https://canary.discord.com https://*.discordsays.com"}
API = "https://discord.com/api/v10"
SESSION_SECONDS = 4 * 3600
TICKET_SECONDS = 600
MOST_SESSIONS = 200
MOST_DESIGNS = 20
SHARE_EVERY = 60
MAX_BODY = 64_000

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _\-]{0,47}", re.ASCII)
_INSTANCE = re.compile(r"[A-Za-z0-9\-]{4,120}", re.ASCII)
_STAGE = ("pose", "at", "yaw", "pitch", "view", "light", "backdrop")
SIZES, CARDS = ("quick", "preview", "sharp"), ("memorial", "milestone", "id", "resident")


class Refused(Exception):
    def __init__(self, text: str, status: int = 400):
        super().__init__(text)
        self.status = status


class Session:
    def __init__(self, user_id: int, channel_id: int, drawing: Optional[asyncio.Lock] = None):
        self.user_id, self.channel_id = user_id, channel_id
        self.until = time.monotonic() + SESSION_SECONDS
        self.drawing = drawing or asyncio.Lock()      # one for all pages the same person has open


def stage_of(ask: dict) -> dict:
    """The camera, pose and light of a request: short texts and numbers. The drawing process checks what they say."""
    return {k: v for k in _STAGE if isinstance(v := ask.get(k), (str, int, float)) and not (isinstance(v, str) and len(v) > 40)}


def name_of(ask: dict) -> str:
    name = str(ask.get("name") or "").strip()
    if not _NAME.fullmatch(name):
        raise Refused("Use letters, digits, spaces, - and _ for the name, 48 at most.")
    return name


class SurvivorWeb(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        c = bot.config
        self.port, self.bind = int(getattr(c, "STUDIO_PORT", 0) or 0), getattr(c, "STUDIO_BIND", "") or "127.0.0.1"
        self.url = str(getattr(c, "STUDIO_PUBLIC_URL", "") or "").rstrip("/")
        self.secret = getattr(c, "DISCORD_CLIENT_SECRET", "") or ""
        self.activity = bool(getattr(c, "STUDIO_ACTIVITY", False)) and bool(self.secret)
        self._runner: Optional[web.AppRunner] = None
        self._sessions: dict = {}                     # token -> Session
        self._tickets: dict = {}                      # ticket -> (user id, channel id, until)
        self._shared: dict = {}                       # user id -> when they last posted a picture
        self._catalog: Optional[bytes] = None
        self._catalog_lock = asyncio.Lock()

    async def cog_load(self) -> None:
        if not self.port:
            print("[Studio] Off (STUDIO_PORT is 0).")
            return
        self._runner = web.AppRunner(self.app(), access_log=None)
        await self._runner.setup()
        await web.TCPSite(self._runner, self.bind, self.port).start()
        print(f"[Studio] Serving on {self.bind}:{self.port}")

    async def cog_unload(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()

    # ---- the command ------------------------------------------------------------------------

    def _cards(self):
        return self.bot.get_cog("Survivors")

    def closed(self) -> str:
        """Why the studio cannot be opened, "" when it can."""
        cog = self._cards()
        if not self.bot.features.is_enabled("survivor_studio"):
            return "The survivor studio is closed right now."
        if self._runner is None or not (self.activity or self.url) or cog is None or not cog.drawer.possible() or not cog.drawer.art:
            return "The survivor studio is not set up on this server yet."
        return ""

    @app_commands.command(name="studio", description="Open the survivor studio: dress and pose a survivor, and share the picture.")
    async def cmd_studio(self, interaction: discord.Interaction) -> None:
        await self.open_studio(interaction)

    async def open_studio(self, interaction: discord.Interaction) -> None:
        """Answer a command or a button with the studio."""
        why = self.closed()
        if why:
            await interaction.response.send_message(why, ephemeral=True)
            return
        if self.activity:
            try:
                await interaction.response.launch_activity()
                return
            except discord.HTTPException as e:
                print(f"[Studio] the Activity did not open: {e}")
                if not self.url or interaction.response.is_done():
                    raise
        view = discord.ui.View()
        view.add_item(discord.ui.Button(label="Open the studio", url=self.link(interaction.user.id, interaction.channel_id or 0)))
        await interaction.response.send_message("Your own door to the survivor studio. It opens once, in the next ten minutes, so do not "
                                                "pass it on.", view=view, ephemeral=True)

    def link(self, user_id: int, channel_id: int) -> str:
        now = time.monotonic()
        self._tickets = {t: v for t, v in self._tickets.items() if v[2] > now and v[0] != user_id}
        ticket = secrets.token_urlsafe(32)
        self._tickets[ticket] = (user_id, channel_id, now + TICKET_SECONDS)
        return f"{self.url}/#t={ticket}"                # after the #: a browser never sends it in an address

    # ---- who is it ----------------------------------------------------------------------------

    async def _identify(self, code: str) -> int:
        """Trade the page's code for the Discord id of the person who gave it."""
        form = {"client_id": str(self.bot.application_id), "client_secret": self.secret, "grant_type": "authorization_code", "code": code}
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as http:
            async with http.post(f"{API}/oauth2/token", data=form) as r:
                token = (await r.json()).get("access_token") if r.status == 200 else None
            if not token:
                raise Refused("Discord did not confirm who you are. Open the studio again.", 403)
            async with http.get(f"{API}/users/@me", headers={"Authorization": f"Bearer {token}"}) as r:
                return int((await r.json())["id"]) if r.status == 200 else 0

    async def _instance(self, instance: str) -> dict:
        """What Discord itself says about an open Activity: who is in it, and where."""
        route = discord.http.Route("GET", "/applications/{application_id}/activity-instances/{instance}",
                                   application_id=self.bot.application_id, instance=instance)
        return await self.bot.http.request(route)

    async def _member(self, user_id: int) -> Optional[discord.Member]:
        guild = self.bot.get_guild(self.bot.config.GUILD_ID)
        if guild is None or not user_id:
            return None
        try:
            return guild.get_member(user_id) or await guild.fetch_member(user_id)
        except discord.HTTPException:
            return None

    async def _enter(self, ask: dict) -> dict:
        if self.closed():
            raise Refused(self.closed(), 403)
        if ask.get("ticket"):
            user_id, channel_id, until = self._tickets.pop(str(ask["ticket"]), (0, 0, 0))
            if until < time.monotonic():
                raise Refused("This link was used or is too old. Get a new one with /studio.", 403)
        else:
            instance = str(ask.get("instance") or "")
            if not self.activity or not ask.get("code") or not _INSTANCE.fullmatch(instance):
                raise Refused("Open the studio in Discord with /studio.", 403)
            user_id = await self._identify(str(ask["code"]))
            try:
                seen = await self._instance(instance)
            except discord.HTTPException:
                seen = {}
            where = seen.get("location") or {}
            if str(user_id) not in [str(u) for u in seen.get("users") or ()] or str(where.get("guild_id")) != str(self.bot.config.GUILD_ID):
                raise Refused("The studio only opens on our own Discord server.", 403)
            channel_id = int(where.get("channel_id") or 0)
        member = await self._member(user_id)
        if member is None:
            raise Refused("The studio is for members of our Discord server.", 403)
        now = time.monotonic()
        self._sessions = {t: s for t, s in self._sessions.items() if s.until > now}
        while len(self._sessions) >= MOST_SESSIONS:
            self._sessions.pop(next(iter(self._sessions)))
        token = secrets.token_urlsafe(32)
        self._sessions[token] = Session(
            user_id, channel_id, next((s.drawing for s in self._sessions.values() if s.user_id == user_id), None))
        me = await self._me(user_id)
        return {"token": token, "name": member.display_name, "designs": sorted(await self._designs(user_id)), "linked": me is not None, **(me or {})}

    # ---- what the page asks ------------------------------------------------------------------------

    async def _designs(self, user_id: int) -> dict:
        return await asyncio.to_thread(self._cards().files.get, f"designs {user_id}") or {}

    async def _me(self, user_id: int) -> Optional[dict]:
        """{look, stage, custom} as on this member's cards now, None when they are not linked to a player."""
        who = await self._cards().who_of(user_id)
        if who is None:
            return None

        def read(book):
            return book.design(who) or {"look": book.character(who)}, book.design(who) is not None
        now, custom = await self._cards().make(read)
        _head, look = await self._ask("clean", look=now["look"])
        return {"look": json.loads(look), "stage": now.get("stage") or {}, "custom": custom}

    async def _my_note(self, user_id: int) -> str:
        cog = self._cards()
        who = await cog.who_of(user_id)
        if who is None:
            raise Refused("Your Discord account is not linked to a player yet. Link it with /linkme.")
        return DESIGN + (await asyncio.to_thread(cog.store.person, who))["key"]

    async def _ask(self, do: str, **what) -> tuple:
        try:
            return await self._cards().drawer.ask(do, survivor_draw.STUDIO, **what)
        except survivor_draw.Refused as e:
            raise Refused(str(e)) from None
        except survivor_draw.NotDrawn as e:
            print(f"[Studio] {e}")
            raise Refused("That could not be drawn.", 503 if "waiting" in str(e) else 500) from None

    async def _draw(self, session: Session, do: str, **what) -> tuple:
        if session.drawing.locked():                  # the page asks for one at a time
            raise Refused("One picture at a time.", 503)
        async with session.drawing:
            head, data = await self._ask(do, **what)
        return data, head["kind"]

    async def render(self, session, ask):
        size = ask.get("size") if ask.get("size") in SIZES else "preview"
        return await self._draw(session, "picture", look=ask.get("look"), size=size, **stage_of(ask))

    async def card(self, session, ask):
        if ask.get("card") not in CARDS:
            raise Refused("There is no such card.")
        return await self._draw(session, "tried", look=ask.get("look"), card=ask["card"], **stage_of(ask))

    async def save(self, session, ask):
        name, designs = name_of(ask), await self._designs(session.user_id)
        if name not in designs and len(designs) >= MOST_DESIGNS:
            raise Refused(f"You have {MOST_DESIGNS} designs. Delete one first.")
        _head, look = await self._ask("clean", look=ask.get("look"))
        designs = {**await self._designs(session.user_id), name: {"look": json.loads(look), "stage": stage_of(ask)}}
        await asyncio.to_thread(self._cards().files.set, f"designs {session.user_id}", designs)
        return {"saved": name, "designs": sorted(designs)}

    async def open(self, session, ask):
        design = (await self._designs(session.user_id)).get(name_of(ask))
        if design is None:
            raise Refused("There is no design of that name.")
        return design

    async def delete(self, session, ask):
        designs = await self._designs(session.user_id)
        designs.pop(name_of(ask), None)
        await asyncio.to_thread(self._cards().files.set, f"designs {session.user_id}", designs)
        return {"designs": sorted(designs)}

    async def wear(self, session, ask):
        """Put this design on the member's own cards."""
        note = await self._my_note(session.user_id)
        _head, look = await self._ask("clean", look=ask.get("look"))
        stage = {k: v for k, v in stage_of(ask).items() if k in ("pose", "at")}
        await asyncio.to_thread(self._cards().files.set, note, {"look": json.loads(look), "stage": stage})
        return {"said": "Your cards show this survivor from now on."}

    async def reset(self, session, _ask):
        """Back to the character as it is in the game."""
        note = await self._my_note(session.user_id)
        await asyncio.to_thread(self._cards().files.set, note, None)
        return {**await self._me(session.user_id), "said": "Your cards show your character again."}

    async def share(self, session, ask):
        """Post the picture in the channel the studio was opened from, where this member may post pictures themself."""
        left = SHARE_EVERY - (time.monotonic() - self._shared.get(session.user_id, -SHARE_EVERY))
        if left > 0:
            raise Refused(f"You just posted a picture. The next one can go out in {int(left) + 1} seconds.")
        channel, member = self.bot.get_channel(session.channel_id), await self._member(session.user_id)
        if channel is None or member is None or getattr(channel, "guild", None) != member.guild:
            raise Refused("The channel you opened the studio from is not there any more.")
        may = channel.permissions_for(member)
        if not (may.view_channel and may.attach_files and
                (may.send_messages_in_threads if isinstance(channel, discord.Thread) else may.send_messages)):
            raise Refused("You may not post pictures in that channel. Open the studio from another one.")
        # noted before the first wait: two clicks at the same moment are one post
        self._shared = {u: t for u, t in self._shared.items() if time.monotonic() - t < SHARE_EVERY} | {session.user_id: time.monotonic()}
        try:
            if ask.get("card"):
                data, kind = await self.card(session, ask)
            else:
                data, kind = await self._draw(session, "picture", look=ask.get("look"), size="share", **stage_of(ask))
            await channel.send(f"-# {member.mention} made this in the survivor studio" + (" (a sample card)" if ask.get("card") else ""),
                               file=discord.File(io.BytesIO(data), filename="survivor." + ("jpg" if kind == "image/jpeg" else "png"),
                                                 description="A survivor designed in the survivor studio"),
                               allowed_mentions=discord.AllowedMentions.none())
        except Refused:
            self._shared.pop(session.user_id, None)
            raise
        except discord.HTTPException as e:
            self._shared.pop(session.user_id, None)
            print(f"[Studio] not posted: {e}")
            raise Refused("The bot could not post in that channel.") from None
        return {"said": f"Posted in #{channel.name}."}

    # ---- the web server ------------------------------------------------------------------------------

    def app(self) -> web.Application:
        app = web.Application(client_max_size=MAX_BODY, middlewares=[self._guard])
        for path in FILES:
            app.router.add_get(path, self._file)
        app.router.add_get("/api/start", self._start)
        app.router.add_get("/api/catalog", self._get_catalog)
        app.router.add_post("/api/enter", self._post_enter)
        app.router.add_post("/api/{do:render|card|save|open|delete|wear|reset|share}", self._post)
        return app

    @web.middleware
    async def _guard(self, request, handler):
        try:
            response = await handler(request)
        except Refused as e:
            response = web.json_response({"error": str(e)}, status=e.status)
        except web.HTTPException as e:
            response = web.json_response({"error": "Too large." if e.status == 413 else "Not here."}, status=e.status)
        except (ConnectionError, asyncio.CancelledError):
            raise
        except Exception as e:                        # noqa: BLE001
            print(f"[Studio] {request.path}: {type(e).__name__}: {e}")
            response = web.json_response({"error": "The studio stumbled. Try again."}, status=500)
        response.headers.update(HEADERS)
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    async def _file(self, request):
        path, kind = FILES[request.path]
        data = await asyncio.to_thread(path.read_bytes)
        response = web.Response(body=data, content_type=kind, charset="utf-8" if kind.startswith("text/") else None)
        response.headers["Cache-Control"] = "public, max-age=86400" if kind.startswith("font/") else "no-cache"
        response.enable_compression()
        return response

    async def _start(self, _request):
        return web.json_response({"mode": "discord", "client_id": str(self.bot.application_id)})

    def _session(self, request) -> Session:
        kind, _, token = request.headers.get("Authorization", "").partition(" ")
        session = self._sessions.get(token) if kind == "Bearer" else None
        if session is None or session.until < time.monotonic():
            raise Refused("Open the studio in Discord with /studio.", 401)
        if not self.bot.features.is_enabled("survivor_studio"):
            raise Refused("The survivor studio is closed right now.", 403)
        return session

    async def _get_catalog(self, request):
        self._session(request)
        async with self._catalog_lock:
            if self._catalog is None:
                _head, data = await self._ask("catalog")
                self._catalog = await asyncio.to_thread(gzip.compress, data, 6)
        if "gzip" in request.headers.get("Accept-Encoding", ""):
            return web.Response(body=self._catalog, content_type="application/json", headers={"Content-Encoding": "gzip"})
        return web.Response(body=await asyncio.to_thread(gzip.decompress, self._catalog), content_type="application/json")

    @staticmethod
    async def _body(request) -> dict:
        if request.content_type != "application/json":
            raise Refused("This page only.", 415)
        try:
            ask = json.loads(await request.read())
        except ValueError:
            ask = None
        if not isinstance(ask, dict):
            raise Refused("That could not be read.")
        return ask

    async def _post_enter(self, request):
        return web.json_response(await self._enter(await self._body(request)))

    async def _post(self, request):
        session = self._session(request)
        done = await getattr(self, request.match_info["do"])(session, await self._body(request))
        if isinstance(done, tuple):
            return web.Response(body=done[0], content_type=done[1])
        return web.json_response(done)


async def setup(bot: commands.Bot):
    await bot.add_cog(SurvivorWeb(bot))
    print("[Studio] Extension loaded.")
