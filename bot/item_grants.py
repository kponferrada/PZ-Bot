"""item_grants.py — give items and kits to a group from Discord, with a public result card.

  /give <item> [count] [faction]   one item for everyone online, a faction or picked players
  /givekit <kit> [faction]         a kit, as one package each
  /kits                            list, make, edit, preview and delete kits

Admin only (`admin_only`, DEFAULT_ROLE). The forms are private; the result card is public, in the channel
where the command ran or in GRANT_CHANNEL_ID. The data, the bridge and the "never twice" rules are in
`grants.py`; this file is the Discord side: screens, the card, and the loop that settles grants the
server had not answered yet and keeps the server's copy of the kits up to date.
"""
from __future__ import annotations

import asyncio
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks

import cards
import grants
import lua_bridge
from checks import admin_only
from command_panel import BLUE, GREEN, RED
from grants import GrantError

GREY_BUTTON = discord.ButtonStyle.secondary
BRAND, OK, WARN, BAD, WAIT = 0xD7A42E, 0x3BA55D, 0xE0B341, 0xD83C3E, 0x5B6270
SCREEN_TIMEOUT = 840          # Discord lets a private message be edited for 15 minutes
PICK_MENUS = 5                # menus of 25 names
PAGE = 25
KIT_PAGE = 12
CARD_TEXT = 3900              # Discord: 4000 characters in one message
NOBODY = discord.AllowedMentions.none()

EVERYONE, FACTION, PICK = "everyone", "faction", "pick"


# ---- text -------------------------------------------------------------------

def esc(text) -> str:
    return discord.utils.escape_mentions(discord.utils.escape_markdown(str(text)))


def code(text) -> str:
    """In a code mark nothing needs escaping, but the mark itself must not end early."""
    return "`" + grants.clean(text, 96).replace("`", "'") + "`"


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def name_list(names, limit: int) -> str:
    """Names with commas; what does not fit is counted."""
    out, size = [], 0
    names = [esc(n) for n in names]
    for i, n in enumerate(names):
        if size + len(n) + 2 > limit:
            return ", ".join(out) + f" and {len(names) - i} more"
        out.append(n)
        size += len(n) + 2
    return ", ".join(out)


def item_name(g: dict, item: str) -> str:
    return esc((g.get("item_names") or g.get("names") or {}).get(item) or item.split(".", 1)[-1])


def items_text(items, names: dict, limit: int, ids: bool = False, sep: str = "\n") -> str:
    out, size = [], 0
    for i, (item, n) in enumerate(items):
        line = f"{n} × {esc(names.get(item) or item.split('.', 1)[-1])}" + (f" `{item}`" if ids else "")
        if size + len(line) + len(sep) > limit:
            return sep.join(out) + f"{sep}and {len(items) - i} more"
        out.append(line)
        size += len(line) + len(sep)
    return sep.join(out)


def gift_title(g: dict) -> str:
    if g["kit"]:
        return f"\U0001f4e6 {esc(g['label'])}"
    return f"\U0001f381 {g['items'][0][1]} × {esc(g['label'])}"


def gift_line(g: dict) -> str:
    if g["kit"]:
        return f"One package each, with {plural(grants.units(g['items']), 'item')} inside"
    return f"`{g['items'][0][0]}`"


def kg(value) -> str:
    return f"{float(value or 0):.1f}".rstrip("0").rstrip(".") + " kg"


# ---- the public card --------------------------------------------------------

def failure_lines(g: dict, scale: float = 1) -> list[str]:
    """One line for each reason: "No room (needs 2 kg): Ann, Bob"."""
    groups: dict[tuple, list] = {}
    for r in grants.rows(g):
        if r["code"] in (grants.RECEIVED, "held", "unsure", grants.UNKNOWN):
            continue
        note = f"{r['got']} of {g['items'][0][1]}" if r["code"] == "partial" and not g["kit"] else r["note"]
        groups.setdefault((r["code"], note), []).append(r["name"])
    out = []
    room = int(max(120, 1100 // max(1, len(groups))) * scale)
    for (code, note), names in groups.items():
        word = grants.WORDS.get(code, code)
        out.append(f"\u274c **{word}**" + (f" ({esc(note[:90])})" if note else "") + f": {name_list(names, room)}")
    return out[:8] + ([f"and {len(out) - 8} more reasons"] if len(out) > 8 else [])


def text_size(container) -> int:
    return sum(len(i.content) for i in container.walk_children() if isinstance(i, discord.ui.TextDisplay))


def result_card(g: dict) -> discord.ui.Container:
    """The public card. Failures come first, and only a full delivery counts as received. Name lists shrink
    until the card fits one message; the counts are always whole."""
    for scale in (1, 0.7, 0.45, 0.25, 0.1):
        container = _card(g, scale)
        if text_size(container) <= CARD_TEXT:
            break
    return container


def _card(g: dict, scale: float) -> discord.ui.Container:
    rows = grants.rows(g)
    total = len(rows)
    got = [r["name"] for r in rows if r["code"] == grants.RECEIVED]
    held = [r["name"] for r in rows if r["code"] == "held"]
    unknown = [r["name"] for r in rows if r["code"] in (grants.UNKNOWN, "unsure")]
    waiting = any(r["code"] == grants.UNKNOWN for r in rows)
    bad = total - len(got) - len(held) - len(unknown)
    each = "" if g["kit"] else f" • {g['items'][0][1]} each"
    if total == 1:
        who = esc(rows[0]["name"])
        if got:
            head = f"**{who} received it**"
        elif waiting:
            head = f"**No answer from the server yet** • for {who}"
        elif held:
            head = f"**{who} gets it at the next login**"
        elif unknown:
            head = f"**Not known whether {who} received it**"
        else:
            head = f"**{who} did not receive it**"
    elif waiting and len(unknown) == total:
        head = f"**No answer from the server yet** • {esc(g['target'])}{each}"
    else:
        head = f"**{len(got)} of {total} received** • {esc(g['target'])}{each}"
    colour = WAIT if unknown else OK if len(got) == total else BAD if not got and not held else WARN

    body: list = [discord.ui.TextDisplay(f"### {gift_title(g)}\n{gift_line(g)}"), discord.ui.TextDisplay(head)]
    blocks: list[str] = []
    if g["kit"]:
        blocks.append("**In the package**\n" + items_text(g["items"], g["item_names"], int(600 * scale), sep=", "))
    if bad:
        title = f"**Did not receive ({bad})**\n" if total > 1 else ""
        blocks.append(title + "\n".join(failure_lines(g, scale)))
    if unknown:
        text = f"**Not known{' yet' if waiting else ''} ({len(unknown)})**\n{name_list(unknown, int(900 * scale))}"
        if waiting:
            text += "\nThe server may be restarting. This card updates by itself when it answers. Nobody gets it twice."
        else:
            text += "\nThe server stopped while it was giving. They are not paid again by themselves: ask them first."
        blocks.append(text)
    if held and total > 1:
        blocks.append(f"**Waits for their next login ({len(held)})**\n{name_list(held, int(500 * scale))}")
    if got and total > 1:
        blocks.append(f"**Received ({len(got)})**\n{name_list(got, int(1800 * scale))}")
    say = g.get("say")
    if say and g.get("said") == "ok":
        one = esc(got[0]) if total == 1 and got else "(name)"
        gift = f"{esc(g['label'])}" if g["kit"] else f"{g['items'][0][1]} x {esc(g['label'])}"
        words = [esc(t).replace("{name}", one).replace("{gift}", gift) for t in (say["title"], say["message"])]
        blocks.append(f"**Announced in game**\n> **{words[0]}**\n> {words[1]}")
    for text in blocks:
        body.append(discord.ui.Separator())
        body.append(discord.ui.TextDisplay(text))
    body.append(discord.ui.Separator())
    by = f"<@{g['by_id']}>" if g.get("by_id") else esc(g.get("by") or "staff")
    body.append(discord.ui.TextDisplay(f"-# Given by {by} • <t:{g['at']}:f> • grant {g['id'].split('-')[-1]}"))
    return discord.ui.Container(*body, accent_colour=colour)


# ---- private screens ----------------------------------------------------------

class Screen(discord.ui.LayoutView):
    """A private card. `build` returns its content; `show` puts a screen in place of this one."""

    colour = BRAND

    def __init__(self, cog: "ItemGrants"):
        super().__init__(timeout=SCREEN_TIMEOUT)
        self.cog = cog
        self.busy = False

    def build(self) -> list:
        raise NotImplementedError

    def draw(self) -> "Screen":
        self.clear_items()
        self.add_item(discord.ui.Container(*self.build(), accent_colour=self.colour))
        return self

    async def show(self, interaction: discord.Interaction, screen: "Screen | None" = None) -> None:
        view = (screen or self).draw()
        if interaction.response.is_done():
            await interaction.edit_original_response(view=view, allowed_mentions=NOBODY)
        else:
            await interaction.response.edit_message(view=view, allowed_mentions=NOBODY)

    def button(self, label: str, action, style=GREY_BUTTON, emoji: str | None = None, disabled: bool = False):
        b = discord.ui.Button(label=label[:80], style=style, emoji=emoji, disabled=disabled)

        async def callback(interaction: discord.Interaction) -> None:
            if self.busy:       # a second press while the first one runs
                await interaction.response.defer()
                return
            self.busy = True
            try:
                await action(interaction)
            finally:
                self.busy = False
        b.callback = callback
        return b

    async def on_error(self, interaction: discord.Interaction, error: Exception, item) -> None:
        await tell(interaction, error)


async def tell(interaction: discord.Interaction, error: Exception) -> None:
    if not isinstance(error, GrantError):
        print(f"[ItemGrants] {type(error).__name__}: {error}")
    text = str(error) if isinstance(error, GrantError) else f"Something went wrong: {error}"
    try:
        view = cards.CardView(cards.card(description=f"⚠️ {text}"[:3500], colour=discord.Colour(BAD)))
        if interaction.response.is_done():
            await interaction.followup.send(view=view, ephemeral=True, allowed_mentions=NOBODY)
        else:
            await interaction.response.send_message(view=view, ephemeral=True, allowed_mentions=NOBODY)
    except discord.HTTPException as exc:
        print(f"[ItemGrants] could not tell the user: {exc}")


def text(value: str) -> discord.ui.TextDisplay:
    return discord.ui.TextDisplay(value[:3900])


class Note(Screen):
    """A card with words and no buttons."""

    def __init__(self, cog, words: str, colour: int = WAIT):
        super().__init__(cog)
        self.words, self.colour = words, colour

    def build(self) -> list:
        return [text(self.words)]


class GiveScreen(Screen):
    """Who gets it: everyone online, a faction or picked players. The names shown are the names paid."""

    def __init__(self, cog, status: dict, *, items, label: str, item_names: dict, kit: str | None = None, weight=0,
                 back: "Screen | None" = None):
        super().__init__(cog)
        self.items, self.label, self.item_names, self.kit, self.weight = items, label, item_names, kit, weight
        self.back = back
        self.status = status
        self.target: str | None = None
        self.names: list[str] = []         # the list that is paid
        self.pool: list[str] = []          # who can be picked
        self.faction: str | None = None
        self.offline = False
        self.say: dict | None = None

    # -- the list

    def take_everyone(self) -> None:
        self.target, self.faction, self.offline = EVERYONE, None, False
        self.names = grants.online(self.status)[0]

    def take_faction(self, name: str | None) -> bool:
        self.target, self.offline = FACTION, False
        f = next((f for f in grants.factions(self.status) if name and f["name"].lower() == name.strip().lower()), None)
        self.faction = f["name"] if f else None
        self.names = list(f["names"]) if f else []
        return f is not None

    def target_text(self) -> str:
        if self.target == EVERYONE:
            return "everyone online"
        if self.target == FACTION:
            return f"faction {self.faction}"
        return "picked players"

    def problem(self) -> str:
        if len(self.names) > 500:
            return "At most 500 players in one grant."
        return ""

    # -- the screen

    def build(self) -> list:
        g = {"kit": self.kit, "label": self.label, "items": self.items}
        rows: list = [text(f"### Give {gift_title(g)}\n{gift_line(g)} • {kg(self.weight)} each")]
        if self.kit:
            rows.append(text(items_text(self.items, self.item_names, 700, sep=", ")))
        online, dead = grants.online(self.status)
        facs = grants.factions(self.status)
        rows += [discord.ui.Separator(), text("**Who gets it?**"), discord.ui.ActionRow(
            self.button(f"Everyone online ({len(online)})", self.on_everyone, BLUE if self.target == EVERYONE else GREY_BUTTON,
                        disabled=not online),
            self.button("A faction", self.on_faction, BLUE if self.target == FACTION else GREY_BUTTON, disabled=not facs),
            self.button("Pick players", self.on_pick, BLUE if self.target == PICK else GREY_BUTTON, disabled=not online))]
        if not online:
            rows.append(text("Nobody is online right now."))
        if self.target == FACTION:
            rows.append(discord.ui.ActionRow(self.faction_menu(facs)))
            if self.faction and not self.kit:
                rows.append(discord.ui.ActionRow(self.button(
                    f"Hold for offline members: {'on' if self.offline else 'off'}", self.on_offline,
                    BLUE if self.offline else GREY_BUTTON)))
        if self.target == PICK:
            for menu in self.pick_menus():
                rows.append(discord.ui.ActionRow(menu))
            if len(self.pool) > PICK_MENUS * PAGE:
                rows.append(text(f"-# The menus hold the first {PICK_MENUS * PAGE} names."))
        if self.names:
            n = len(self.names)
            each = "1 package" if self.kit else str(self.items[0][1])
            rows += [discord.ui.Separator(), text(
                (f"**These {n} players get {each} each**" if n > 1 else f"**This player gets {each}**")
                + f"\n{name_list(self.names, 1900)}")]
            on = {x.lower() for x in online}
            away = [x for x in self.names if x.lower() not in on]
            down = [x for x in self.names if x.lower() in dead]
            if away and self.offline:
                rows.append(text(f"-# Offline, it waits for their next login: {name_list(away, 300)}"))
            if down:
                rows.append(text(f"-# Dead right now, so they will get nothing: {name_list(down, 300)}"))
            rows.append(text("-# The list is fixed now. Press the target again to refresh it."))
        if self.problem():
            rows.append(text(f"⚠️ {self.problem()}"))
        rows += [discord.ui.Separator(), discord.ui.ActionRow(*self.last_row())]
        return rows

    def last_row(self) -> list:
        n = len(self.names)
        out = [self.button(f"Give to {plural(n, 'player')}" if n else "Give", self.on_give, GREEN,
                           disabled=not n or bool(self.problem())),
               self.button(f"Announcement: {self.say['title'][:40]}" if self.say else "Announcement: none", self.on_say,
                           BLUE if self.say else GREY_BUTTON, "\U0001f4e3")]
        if self.say:
            out.append(self.button("No announcement", self.on_unsay))
        out.append(self.button("Back" if self.back else "Cancel", self.on_cancel))
        return out

    def faction_menu(self, facs) -> discord.ui.Select:
        menu = discord.ui.Select(placeholder="Choose a faction", options=[
            discord.SelectOption(label=(f["name"] + (f" [{f['tag']}]" if f["tag"] else ""))[:100], value=str(i),
                                 description=f"{len(f['names'])} online of {f['members']}", default=f["name"] == self.faction)
            for i, f in enumerate(facs[:25])])

        async def callback(interaction: discord.Interaction) -> None:
            self.take_faction(facs[int(menu.values[0])]["name"])
            await self.show(interaction)
        menu.callback = callback
        return menu

    def pick_menus(self) -> list:
        out = []
        pool = self.pool[:PICK_MENUS * PAGE]
        for i in range(0, len(pool), PAGE):
            part = pool[i:i + PAGE]
            menu = discord.ui.Select(placeholder=f"{part[0]} to {part[-1]}"[:150], min_values=0, max_values=len(part), options=[
                discord.SelectOption(label=n[:100], value=str(i + k), default=n in self.names) for k, n in enumerate(part)])

            async def callback(interaction: discord.Interaction, menu=menu, part=part) -> None:
                chosen = {pool[int(v)] for v in menu.values}
                keep = (set(self.names) - set(part)) | chosen
                self.names = [n for n in pool if n in keep]
                await self.show(interaction)
            menu.callback = callback
            out.append(menu)
        return out

    # -- presses

    async def fresh(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        self.status = await self.cog.status()

    async def on_everyone(self, interaction) -> None:
        await self.fresh(interaction)
        self.take_everyone()
        await self.show(interaction)

    async def on_faction(self, interaction) -> None:
        await self.fresh(interaction)
        self.take_faction(self.faction)
        await self.show(interaction)

    async def on_pick(self, interaction) -> None:
        await self.fresh(interaction)
        self.pool = sorted(grants.online(self.status)[0], key=str.lower)
        here = set(self.names) if self.target == PICK else set()
        self.target, self.faction, self.offline = PICK, None, False
        self.names = [n for n in self.pool if n in here]
        await self.show(interaction)

    async def on_offline(self, interaction) -> None:
        if self.offline:
            self.take_faction(self.faction)
            await self.show(interaction)
            return
        await interaction.response.defer()
        section = await self.cog.ask(interaction.user, "faction", "faction", faction=self.faction)
        self.names = grants.lines(section.get("online")) + grants.lines(section.get("offline"))
        self.offline = True
        await self.show(interaction)

    async def on_say(self, interaction) -> None:
        await interaction.response.send_modal(SayForm(self))

    async def on_unsay(self, interaction) -> None:
        self.say = None
        await self.show(interaction)

    async def on_cancel(self, interaction) -> None:
        self.stop()
        await self.show(interaction, self.back or Note(self.cog, "Cancelled. Nothing was given."))

    async def on_give(self, interaction) -> None:
        user = interaction.user
        g = grants.new_grant(items=self.items, names=self.names, label=self.label, target=self.target_text(), kit=self.kit,
                             item_names=self.item_names, offline=self.offline, by=user.display_name, by_id=str(user.id),
                             say=self.say)
        await self.show(interaction, Note(self.cog, f"### Giving {gift_title(g)}\nTo {plural(len(g['names']), 'player')}…"))
        self.stop()
        await self.cog.give(interaction, g, self)


class DoneScreen(Screen):
    def __init__(self, cog, g: dict, where: str):
        super().__init__(cog)
        self.g, self.where = g, where
        n, total = len(grants.received(g)), len(g["names"])
        self.colour = WAIT if grants.missing(g) else OK if n == total else WARN if n else BAD

    def again(self) -> list[str]:
        return [r["name"] for r in grants.rows(self.g) if r["code"] in grants.RETRY]

    def build(self) -> list:
        g = self.g
        if grants.missing(g):
            return [text(f"### No answer yet\nThe card in {self.where} updates by itself when the server answers. "
                         "Do not give it again until then.")]
        rows: list = [text(f"### Done: {len(grants.received(g))} of {len(g['names'])} received\nThe result is posted in {self.where}.")]
        fails = failure_lines(g)
        if fails:
            rows.append(text("\n".join(fails)))
        if g.get("say") and g.get("said") not in ("ok", "nobody"):
            rows.append(text("⚠️ The announcement did not go out."))
        n = len(self.again())
        if n:
            rows.append(discord.ui.ActionRow(self.button(
                "Try the missed one again" if n == 1 else f"Try the {n} missed ones again", self.on_again, BLUE)))
        return rows

    async def on_again(self, interaction) -> None:
        old, user = self.g, interaction.user
        say = {**old["say"], "scope": "recipients"} if old.get("say") else None
        g = grants.new_grant(items=old["items"], names=self.again(), label=old["label"], target=f"{old['target']}, second try",
                             kit=old["kit"], item_names=old["item_names"], offline=old["offline"], by=user.display_name,
                             by_id=str(user.id), say=say)
        await self.show(interaction, Note(self.cog, f"### Giving {gift_title(g)}\nTo {plural(len(g['names']), 'player')}…"))
        self.stop()
        await self.cog.give(interaction, g, None)


class SayForm(discord.ui.Modal):
    """The announcement in the game."""

    def __init__(self, screen: GiveScreen):
        super().__init__(title="Announcement in the game")
        self.screen = screen
        say = screen.say or {"title": "", "message": "", "scope": "recipients", "show": "card"}
        self.headline = discord.ui.TextInput(max_length=60, default=say["title"] or None)
        self.words = discord.ui.TextInput(max_length=300, style=discord.TextStyle.paragraph, default=say["message"] or None)
        self.scope = discord.ui.Select(options=[
            discord.SelectOption(label="Only the players who received it", value="recipients", default=say["scope"] == "recipients"),
            discord.SelectOption(label="Everyone online", value="all", default=say["scope"] == "all")])
        self.how = discord.ui.Select(options=[
            discord.SelectOption(label="Card on the screen and a chat line", value="card", default=say["show"] == "card"),
            discord.SelectOption(label="Chat only", value="chat", default=say["show"] == "chat")])
        for label, what, note in (("Headline", self.headline, "Shown in gold on the card."),
                                  ("Message", self.words, "{name} is the player's name, {gift} is what they got."),
                                  ("Who sees it", self.scope, None), ("Show it as", self.how, None)):
            self.add_item(discord.ui.Label(text=label, description=note, component=what))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        say = {"title": grants.clean(self.headline.value, 60), "message": grants.clean(self.words.value, 300),
               "scope": (self.scope.values or ["recipients"])[0], "show": (self.how.values or ["card"])[0]}
        if not say["title"] or not say["message"]:
            raise GrantError("Write a headline and a message.")
        if grants.command_size("grantsay", grant="9" * 24, **say) > grants.COMMAND_MAX:
            raise GrantError("That text has too many emoji or special letters for the bridge. Shorten it.")
        self.screen.say = say
        await self.screen.show(interaction)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        await tell(interaction, error)


# ---- kits ---------------------------------------------------------------------

def kit_line(kit: dict) -> str:
    line = f"**{esc(kit['name'])}** • {plural(len(kit['items']), 'kind')}, {plural(grants.units(kit['items']), 'item')}"
    if kit.get("game"):
        line += " • made in the game"
    if kit.get("missing"):
        line += " • ⚠️ an item is gone"
    return line + (f"\n-# {esc(grants.clean(kit['desc'], 90))}" if kit["desc"] else "")


class KitList(Screen):
    def __init__(self, cog, game: list[dict], trouble: str = "", page: int = 0):
        super().__init__(cog)
        self.game, self.trouble, self.page = game, trouble, page

    def kits(self) -> list[dict]:
        return self.cog.kits.sorted() + sorted(self.game, key=lambda k: k["name"].lower())

    def build(self) -> list:
        kits = self.kits()
        pages = max(1, -(-len(kits) // KIT_PAGE))
        self.page = min(self.page, pages - 1)
        shown = kits[self.page * KIT_PAGE:(self.page + 1) * KIT_PAGE]
        rows: list = [text("### \U0001f4e6 Kits\nPackages the staff make here and give to players. Staff can also give them in the game "
                           "(Staff Console > Rewards > Give a kit). Players never see them in the Kits window."), discord.ui.Separator(),
                      text("\n".join(kit_line(k) for k in shown) or "No kits yet.")]
        if self.trouble:
            rows.append(text(f"-# The kits made in the game are not listed: {self.trouble}"))
        rows.append(discord.ui.Separator())
        if shown:
            menu = discord.ui.Select(placeholder="Open a kit", options=[
                discord.SelectOption(label=k["name"][:100], value=str(i), description="Made in the game" if k.get("game") else None)
                for i, k in enumerate(shown)])

            async def callback(interaction: discord.Interaction) -> None:
                await self.show(interaction, KitScreen(self.cog, shown[int(menu.values[0])], self))
            menu.callback = callback
            rows.append(discord.ui.ActionRow(menu))
        last = [self.button("New kit", self.on_new, GREEN)]
        if pages > 1:
            last += [self.button("Previous", self.on_prev, disabled=self.page == 0),
                     self.button("Next", self.on_next, disabled=self.page >= pages - 1)]
        rows.append(discord.ui.ActionRow(*last))
        return rows

    async def on_new(self, interaction) -> None:
        await interaction.response.send_modal(KitForm(self.cog, KitDraft(self.cog, self)))

    async def on_prev(self, interaction) -> None:
        self.page -= 1
        await self.show(interaction)

    async def on_next(self, interaction) -> None:
        self.page += 1
        await self.show(interaction)


class KitScreen(Screen):
    def __init__(self, cog, kit: dict, back: KitList):
        super().__init__(cog)
        self.kit, self.back = kit, back

    def build(self) -> list:
        k = self.kit
        rows: list = [text(f"### \U0001f4e6 {esc(k['name'])}" + (f"\n{esc(k['desc'])}" if k["desc"] else "")), discord.ui.Separator(),
                      text(items_text(k["items"], k["names"], 2400, ids=True)),
                      text(f"**{plural(grants.units(k['items']), 'item')}, {kg(k['weight'])}** of {grants.MAX_WEIGHT} kg")]
        if k.get("game"):
            rows.append(text("-# Made in the game: staff change it in Staff Console > Rewards > Kits. Giving it here is no claim; the "
                             "player's limit and cooldown stay as they are." + ("" if k["shown"] else " Players do not see it now.")))
            if k["missing"]:
                rows.append(text(f"⚠️ Not an item on this server: {code(k['missing'])}"))
            buttons = [self.button("Give", self.on_give, GREEN), self.button("Back", self.on_back)]
        else:
            rows.append(text(f"-# Changed by <@{k['by_id']}> • <t:{k['at']}:f>"))
            buttons = [self.button("Give", self.on_give, GREEN), self.button("Edit", self.on_edit, BLUE),
                       self.button("Delete", self.on_delete, RED), self.button("Back", self.on_back)]
        return rows + [discord.ui.Separator(), discord.ui.ActionRow(*buttons)]

    async def on_give(self, interaction) -> None:
        await interaction.response.defer()
        await self.show(interaction, await self.cog.give_kit_screen(interaction.user, self.kit, back=self))

    async def on_edit(self, interaction) -> None:
        await interaction.response.send_modal(KitForm(self.cog, KitDraft(self.cog, self, self.kit)))

    async def on_delete(self, interaction) -> None:
        await self.show(interaction, KitDelete(self.cog, self.kit, self))

    async def on_back(self, interaction) -> None:
        await self.show(interaction, self.back)


class KitDelete(Screen):
    colour = BAD

    def __init__(self, cog, kit: dict, back: KitScreen):
        super().__init__(cog)
        self.kit, self.back = kit, back

    def build(self) -> list:
        return [text(f"### Delete the kit {esc(self.kit['name'])}?\nThis cannot be undone. Staff in the game lose it too. "
                     "Packages already given stay with their players."),
                discord.ui.ActionRow(self.button("Delete it", self.on_yes, RED), self.button("Keep it", self.on_no))]

    async def on_yes(self, interaction) -> None:
        self.cog.kits.delete(self.kit["id"])
        print(f"[ItemGrants] {interaction.user} deleted the kit {lua_bridge.log_value(self.kit['name'])}")
        self.cog.sync_soon()
        await self.show(interaction, self.back.back)

    async def on_no(self, interaction) -> None:
        await self.show(interaction, self.back)


class KitDraft(Screen):
    """A kit that is not saved yet: the form's answers and what the server says of them."""

    colour = WARN

    def __init__(self, cog, back: Screen, kit: dict | None = None):
        super().__init__(cog)
        self.back = back
        self.kit_id, self.rev = (kit["id"], kit["rev"]) if kit else (None, None)
        self.name = kit["name"] if kit else ""
        self.desc = kit["desc"] if kit else ""
        self.typed = "\n".join(f"{i} {n}" for i, n in kit["items"]) if kit else ""
        self.items: list = []
        self.names: dict = {}
        self.missing: list[str] = []
        self.weight = 0
        self.why = ""          # why it cannot be saved
        self.found = ""

    def build(self) -> list:
        rows: list = [text(f"### {'Edit kit' if self.kit_id else 'New kit'}: {esc(self.name) or '(no name)'}\nNot saved yet"
                           + (f"\n{esc(self.desc)}" if self.desc else "")), discord.ui.Separator()]
        good = [i for i in self.items if i[0] not in self.missing]
        if good:
            rows.append(text(items_text(good, self.names, 1600, ids=True)))
        if self.missing:
            rows.append(text(f"❌ **Not an item on this server:** {', '.join(code(m) for m in self.missing)}"[:500]))
        if self.why:
            rows.append(text(f"❌ {self.why}"[:400]))
        if self.items and not self.why and not self.missing:
            rows.append(text(f"**{plural(grants.units(self.items), 'item')}, {kg(self.weight)}** of {grants.MAX_WEIGHT} kg"))
        if self.found:
            rows.append(text(self.found[:800]))
        ready = bool(self.items) and not self.why and not self.missing
        return rows + [discord.ui.Separator(), discord.ui.ActionRow(
            self.button("Save", self.on_save, GREEN, disabled=not ready), self.button("Edit the list", self.on_edit, BLUE),
            self.button("Find an item", self.on_find), self.button("Cancel", self.on_cancel))]

    async def check(self, user) -> None:
        """Read the form and ask the server about every item."""
        self.items, self.names, self.missing, self.weight, self.why, self.found = [], {}, [], 0, "", ""
        try:
            if not self.name:
                raise GrantError("Give the kit a name.")
            other = self.cog.kits.by_name(self.name)
            if other and other["id"] != self.kit_id:
                raise GrantError(f"There is already a kit called {esc(other['name'])}.")
            items = grants.parse_items(self.typed)
            self.items, self.names, self.missing, self.weight = await self.cog.check_items(user, items)
            if len(self.items) > grants.MAX_ROWS or any(n > grants.MAX_COUNT for _, n in self.items):
                raise GrantError(f"At most {grants.MAX_ROWS} different items and {grants.MAX_COUNT} of one.")
            if not self.missing and float(self.weight) > grants.MAX_WEIGHT:
                raise GrantError(f"The package weighs {kg(self.weight)}. The limit is {grants.MAX_WEIGHT} kg.")
        except GrantError as exc:
            self.why = str(exc)

    async def on_save(self, interaction) -> None:
        user = interaction.user
        kit = self.cog.kits.save(name=self.name, desc=self.desc, items=self.items, names=self.names, weight=self.weight,
                                 by=user.display_name, by_id=str(user.id), kit_id=self.kit_id, rev=self.rev)
        print(f"[ItemGrants] {user} saved the kit {lua_bridge.log_value(kit['name'])} (rev {kit['rev']})")
        self.cog.sync_soon()
        top = self.back.back if isinstance(self.back, KitScreen) else self.back
        await self.show(interaction, KitScreen(self.cog, kit, top))

    async def on_edit(self, interaction) -> None:
        await interaction.response.send_modal(KitForm(self.cog, self))

    async def on_find(self, interaction) -> None:
        await interaction.response.send_modal(FindForm(self))

    async def on_cancel(self, interaction) -> None:
        await self.show(interaction, self.back)


class KitForm(discord.ui.Modal):
    def __init__(self, cog, draft: KitDraft):
        super().__init__(title="Edit kit" if draft.kit_id else "New kit")
        self.cog, self.draft = cog, draft
        self.name_box = discord.ui.TextInput(max_length=grants.NAME_MAX, default=draft.name or None)
        self.desc_box = discord.ui.TextInput(max_length=grants.DESC_MAX, required=False, default=draft.desc or None)
        self.items_box = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=2500, default=draft.typed[:2500] or None,
                                              placeholder="Base.Nails 30\nBase.Hammer 1")
        self.add_item(discord.ui.Label(text="Name", component=self.name_box))
        self.add_item(discord.ui.Label(text="Description (optional)", component=self.desc_box))
        self.add_item(discord.ui.Label(text="Items", component=self.items_box,
                                       description=f"One a line: item id, then how many. At most {grants.MAX_ROWS} lines."))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        d = self.draft
        d.name = grants.clean(self.name_box.value, grants.NAME_MAX)
        d.desc = grants.clean(self.desc_box.value, grants.DESC_MAX)
        d.typed = self.items_box.value
        await interaction.response.defer()
        await d.check(interaction.user)
        await d.show(interaction)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        await tell(interaction, error)


class FindForm(discord.ui.Modal):
    def __init__(self, draft: KitDraft):
        super().__init__(title="Find an item")
        self.draft = draft
        self.query = discord.ui.TextInput(max_length=60, placeholder="nails")
        self.add_item(discord.ui.Label(text="Part of the item's name or id", component=self.query))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        self.draft.found = await self.draft.cog.find(interaction.user, self.query.value)
        await self.draft.show(interaction)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        await tell(interaction, error)


# ---- the cog ------------------------------------------------------------------

class ItemGrants(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.kits = grants.Kits(grants.KITS_FILE)
        self.open = grants.OpenGrants(grants.GRANTS_FILE)
        self.lock = asyncio.Lock()          # one command at a time: the bridge has one command file
        self.running: set[str] = set()      # grants give() is working on
        self.game_cache: list[dict] = []    # the game's kits as last read (for the name suggestions)
        self._sync_after = 0.0

    async def cog_load(self) -> None:
        self.upkeep.start()

    async def cog_unload(self) -> None:
        self.upkeep.cancel()

    # -- the bridge

    async def status(self) -> dict:
        status = await lua_bridge.read_discord_status()
        if not status:
            raise GrantError(grants.NO_ANSWER)
        if not grants.supported(status):
            raise GrantError(grants.OLD_SERVER)
        return status

    async def command(self, user, command: str, **kwargs) -> dict:
        async with self.lock:
            return await lua_bridge.discord_command(command, by=user.display_name, by_id=str(user.id), **kwargs)

    async def ask(self, user, command: str, section: str, **kwargs) -> dict:
        return grants.answer(await self.command(user, command, **kwargs), section)

    async def check_items(self, user, items) -> tuple[list, dict, list, float]:
        """(items with full ids, id -> name, the unknown ones, the package's weight)."""
        section = await self.ask(user, "itemcheck", "itemcheck", items=grants.items_arg(items))
        out: dict[str, int] = {}
        names, missing = {}, []
        for row in lua_bridge.keyed(section, "i"):
            item = str(row.get("id") if row.get("ok") else row.get("ask"))
            out[item] = out.get(item, 0) + int(row.get("count") or 1)
            if row.get("ok"):
                names[item] = str(row.get("name") or item)
            else:
                missing.append(item)
        if not out:
            raise GrantError("The server's answer had no items in it. Try again.")
        return list(out.items()), names, missing, section.get("weight") or 0

    async def find(self, user, query: str) -> str:
        outcome = await self.command(user, "finditem", query=query)
        result = outcome.get("result")
        if not result:
            return f"⚠️ {grants.NO_ANSWER}"
        rows = [r for r in lua_bridge.keyed((outcome.get("status") or {}).get("lookup"), "i") if isinstance(r, dict)]
        if not result.get("ok") or not rows:
            return f"No item matches {code(query)}."
        return "**Found**\n" + "\n".join(f"`{r.get('id')}` {esc(r.get('name'))}" for r in rows[:12])

    async def game_kits(self, user) -> tuple[list[dict], str]:
        """(the game's kits, why they could not be read)."""
        try:
            self.game_cache = grants.game_kits(await self.ask(user, "kitlist", "gamekits"))
            return self.game_cache, ""
        except GrantError as exc:
            return [], str(exc)

    # -- giving

    def channel_for(self, interaction: discord.Interaction):
        wanted = getattr(self.bot.config, "GRANT_CHANNEL_ID", 0)
        return (self.bot.get_channel(wanted) if wanted else None) or interaction.channel

    async def give_kit_screen(self, user, kit: dict, back: Screen | None = None) -> GiveScreen:
        """The kit's items are checked again now: a mod may have gone since it was saved."""
        status = await self.status()
        if kit.get("game"):
            fresh, trouble = await self.game_kits(user)
            if trouble:
                raise GrantError(trouble)
            kit = next((k for k in fresh if k["id"] == kit["id"]), None)
            if not kit:
                raise GrantError("That kit is gone from the game.")
        items, names, missing, weight = await self.check_items(user, [tuple(i) for i in kit["items"]])
        if missing:
            raise GrantError(f"This kit cannot be given. Not an item on this server: {', '.join(missing)}")
        return GiveScreen(self, status, items=items, label=kit["name"], item_names=names, kit=kit["name"], weight=weight, back=back)

    async def give(self, interaction: discord.Interaction, g: dict, screen: GiveScreen | None) -> None:
        """Post the card, write the grant down, give, and keep the card up to date."""
        channel = self.channel_for(interaction)
        note = Note(self, "")
        try:
            message = await channel.send(view=cards.CardView(result_card(g)), allowed_mentions=NOBODY)
        except (discord.HTTPException, AttributeError) as exc:
            where = getattr(channel, "mention", "this channel")
            note.words, note.colour = f"⚠️ I cannot post the result card in {where} ({exc}), so nothing was given.", BAD
            await note.show(interaction, note)
            return
        g["channel_id"], g["message_id"] = channel.id, message.id
        self.running.add(g["id"])
        try:
            try:
                self.open.save(g)
            except OSError as exc:
                grants.mark(g, g["names"], grants.NOT_RUN, "the bot could not write the grant down")
                print(f"[ItemGrants] {grants.GRANTS_FILE.name} could not be written, nothing given: {exc}")
            else:
                head = (await lua_bridge.read_discord_status() or {}).get("grants") or {}
                async with self.lock:
                    await grants.run(g, int(head.get("maxUnits") or 3000), int(head.get("maxPlayers") or 100))
                    await grants.announce(g)
            await self.settled(g, message)
        finally:
            self.running.discard(g["id"])
        print(f"[ItemGrants] {g['by']} gave {lua_bridge.log_value(g['label'])} (grant {g['id']}): "
              f"{len(grants.received(g))} of {len(g['names'])} received, {len(grants.missing(g))} not known")
        try:
            await note.show(interaction, DoneScreen(self, g, channel.mention))
        except discord.HTTPException as exc:
            print(f"[ItemGrants] the private card could not be updated: {exc}")

    async def settled(self, g: dict, message=None) -> None:
        """Write the grant's state down and redraw its card."""
        if grants.finished(g):
            g["settled"] = True
        try:
            self.open.save(g)
        except OSError as exc:
            print(f"[ItemGrants] {grants.GRANTS_FILE.name} could not be written: {exc}")
        try:
            if message is None:
                channel = self.bot.get_channel(g["channel_id"])
                message = channel.get_partial_message(g["message_id"]) if channel else None
            if message is not None:
                await message.edit(view=cards.CardView(result_card(g)), allowed_mentions=NOBODY)
        except discord.HTTPException as exc:
            print(f"[ItemGrants] the card of grant {g['id']} could not be updated: {exc}")

    # -- the loop: grants without an answer, and the server's copy of the kits

    def sync_soon(self) -> None:
        self._sync_after = 0.0
        if self.upkeep.is_running():
            self.upkeep.restart()

    @tasks.loop(seconds=60)
    async def upkeep(self) -> None:
        for job in (self.settle, self.sync_kits):
            try:
                await job()
            except Exception as exc:
                print(f"[ItemGrants] {job.__name__} failed: {type(exc).__name__}: {exc}")

    @upkeep.before_loop
    async def _ready(self) -> None:
        await self.bot.wait_until_ready()

    async def settle(self) -> None:
        for g in [g for g in list(self.open.items.values()) if g["id"] not in self.running]:
            before = (len(grants.missing(g)), g.get("said"))
            if time.time() - g["at"] > grants.SETTLE_SECONDS:
                grants.mark(g, grants.missing(g), "unsure")
                g["settled"] = True
                await self.settled(g)
                continue
            async with self.lock:
                if grants.missing(g):
                    await grants.ask_status(g)
                await grants.announce(g)
            if grants.finished(g) or before != (len(grants.missing(g)), g.get("said")):
                await self.settled(g)

    async def sync_kits(self) -> None:
        if time.monotonic() < self._sync_after or not (self.kits.kits or self.kits.dropped):
            return
        if not await lua_bridge.uses_blib2():
            return
        put, drop = self.kits.out_of_step(await lua_bridge.read_discord_status())
        for command, kwargs in ([("kitput", grants.kitput_args(k)) for k in put] + [("kitdrop", {"kit": i}) for i in drop])[:8]:
            async with self.lock:
                outcome = await lua_bridge.discord_command(command, by="PZ-Bot", **kwargs)
            if not (outcome.get("result") or {}).get("ok"):
                self._sync_after = time.monotonic() + 600     # no answer or refused: not every minute
                return

    # -- commands

    async def _start(self, interaction: discord.Interaction) -> bool:
        await interaction.response.defer(ephemeral=True)
        if self.bot.features.is_disabled("item_grants"):
            await tell(interaction, GrantError("Item grants are turned off. Turn them on with `/enable item_grants`."))
            return False
        return True

    async def _open(self, interaction: discord.Interaction, screen: Screen) -> None:
        await interaction.followup.send(view=screen.draw(), ephemeral=True, allowed_mentions=NOBODY)

    @staticmethod
    def _choose(screen: GiveScreen, faction: str) -> None:
        if faction.strip() and not screen.take_faction(faction):
            raise GrantError(f"No faction called {esc(faction)} has anyone online.")

    @app_commands.command(name="give", description="Give an item to everyone online, a faction or picked players.")
    @app_commands.describe(item="Item id, e.g. Base.Axe (try /finditem)", count="How many each (1-100)",
                           faction="A faction's name (blank: choose on the next screen)")
    @admin_only()
    async def cmd_give(self, interaction: discord.Interaction, item: str, count: app_commands.Range[int, 1, 100] = 1,
                       faction: str = "") -> None:
        if not await self._start(interaction):
            return
        try:
            if not grants.ITEM_RE.match(item.strip()):
                raise GrantError(f"{code(item)} is not an item id. Search one with /finditem.")
            if not 1 <= count <= grants.MAX_COUNT:
                raise GrantError(f"From 1 to {grants.MAX_COUNT} each.")
            status = await self.status()
            section = await self.ask(interaction.user, "itemcheck", "itemcheck", items=f"{item.strip()}={count}")
            row = section.get("i1") or {}
            if not row.get("ok"):
                raise GrantError(f"{code(item)} is not an item on this server. Nothing was given.\n"
                                 + await self.find(interaction.user, item.strip().split(".")[-1]))
            full, name = str(row["id"]), str(row.get("name") or row["id"])
            screen = GiveScreen(self, status, items=[(full, count)], label=name, item_names={full: name},
                                weight=float(row.get("weight") or 0) * count)
            self._choose(screen, faction)
            await self._open(interaction, screen)
        except GrantError as exc:
            await tell(interaction, exc)

    @app_commands.command(name="givekit", description="Give a kit, as one package each, to a group of players.")
    @app_commands.describe(kit="The kit's name (see /kits)", faction="A faction's name (blank: choose on the next screen)")
    @admin_only()
    async def cmd_givekit(self, interaction: discord.Interaction, kit: str, faction: str = "") -> None:
        if not await self._start(interaction):
            return
        try:
            found = self.kits.kits.get(kit[2:]) if kit.startswith("d:") else None
            found = found or self.kits.by_name(kit)
            if not found:
                game, trouble = await self.game_kits(interaction.user)
                found = next((k for k in game if kit == f"g:{k['id']}" or k["name"].lower() == kit.strip().lower()), None)
                if not found:
                    raise GrantError(trouble or f"There is no kit called {esc(kit)}. See /kits.")
            screen = await self.give_kit_screen(interaction.user, found)
            self._choose(screen, faction)
            await self._open(interaction, screen)
        except GrantError as exc:
            await tell(interaction, exc)

    @app_commands.command(name="kits", description="List, make, edit, preview and delete kits to give to players.")
    @admin_only()
    async def cmd_kits(self, interaction: discord.Interaction) -> None:
        if not await self._start(interaction):
            return
        game, trouble = await self.game_kits(interaction.user)
        await self._open(interaction, KitList(self, game, trouble))

    @cmd_givekit.autocomplete("kit")
    async def _kit_ac(self, interaction: discord.Interaction, current: str):
        cur = (current or "").lower()
        rows = [(k["name"], f"d:{k['id']}") for k in self.kits.sorted()]
        rows += [(f"{k['name']} (made in the game)", f"g:{k['id']}") for k in self.game_cache]
        return [app_commands.Choice(name=n[:100], value=v) for n, v in rows if cur in n.lower()][:25]

    @cmd_give.autocomplete("faction")
    @cmd_givekit.autocomplete("faction")
    async def _faction_ac(self, interaction: discord.Interaction, current: str):
        try:
            rows = grants.factions(await lua_bridge.read_discord_status())
        except Exception:
            rows = []
        cur = (current or "").lower()
        return [app_commands.Choice(name=f"{f['name']} ({len(f['names'])} online)"[:100], value=f["name"][:100])
                for f in rows if cur in f["name"].lower()][:25]


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(ItemGrants(bot))
