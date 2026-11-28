"""whitelist.py — whitelist request form (button → modal → CSV → approval → players.db).

Flow:
  1. An admin runs `/whitelistsetup`, which posts a persistent "Apply for
     Whitelist" button into the whitelist channel (WHITELIST_CHANNEL_ID).
  2. A user clicks the button → a modal opens asking for username, password
     and SteamID (the character lore question is gone, user 2026-10-25; the
     CSV keeps its column, blank for new requests). A requester whose Discord
     account is already linked to an in-game account (RankSync; approval links
     them) can't apply again, and neither can one with a request still pending
     (never acted on by staff): the button and /whitelist say so instead of
     opening the form, and a form sent anyway (opened before) is refused, not
     saved. An admin's /unlinkname (account deleted, reset or renamed) or
     /whitelistcancel (a pending request that should no longer count) lets
     them apply again.
  3. On submit the request is appended to a CSV on the bot host and forwarded to
     the approval channel (WHITELIST_APPROVAL_CHANNEL_ID) with Approve/Deny
     buttons.
  4. Approve → adds the user over RCON (`adduser` + `addSteamID` so the account
     is bound to a single SteamID), records the RCON command in `Code`, the admin
     in `Whitelisted By`, flags `isWhitelisted`, links the requester's Discord
     account to the username (as `/linkme` would, through RankSync), gives them
     the whitelist role (WHITELIST_ROLE_ID, if set) and DMs a welcome message.
     The link is skipped if either side is already linked.
     Deny → asks the admin for a reason, records it in `Notes`, and DMs the
     requester the denial reason.
  5. After approval the card keeps four buttons:
     - Change Username → PZ has no rename command, so the bot creates the new
       account (`adduser`) and then removes the old one. PZ keeps characters
       per username, so the player starts without their old character. The
       Discord link (rank_links.json) moves to the new name.
     - Change Password → `removeuser` + `adduser` with the new password (the
       stored password is a hash; if re-adding fails the old one is restored).
     - Check Status → the account on the server whitelist (SteamID, access
       level, last connection), whether the player is online, and the link.
     - Delete Account → removes the account over RCON (`removeuser` deletes
       its row from the server's account database, db/<server>.db;
       `removeSteamID` drops the SteamID), checks the row is really gone,
       unlinks the Discord account from it (so they can apply again), takes
       the whitelist role away, records the reason in `Notes`, and updates the
       form. The character stays in the world's players.db (see README).
       `/whitelistremove` does the same without a request card.
       `/whitelistclear confirm:CLEAR WHITELIST` does it for every approved
       request at once (staff accounts kept); `/seasonreset` reuses it.
     Name and password changes are refused while the player is online, update
     the CSV and the card, and DM the requester their new login.

The Approve/Deny buttons are *persistent* — their `custom_id` encodes the
request id, so they keep working across bot restarts (views are re-registered
from the CSV on startup).

CSV columns (see config.env.example → WHITELIST_CSV_PATH):
  Timestamp | Username | Password | Discord Username | SteamID | Code |
  withCharacterLore | isWhitelisted | Whitelisted By | Notes | request_id | discord_id
  (`request_id` and `discord_id` are internal trailing keys: `request_id` matches
  a request back to its approval buttons, `discord_id` lets the bot DM the
  requester after a restart.)

Config (see config.env.example):
  WHITELIST_CHANNEL_ID          — channel that holds the request button.
  WHITELIST_APPROVAL_CHANNEL_ID — channel that receives new requests.
  WHITELIST_CSV_PATH            — where requests are stored (default whitelist_requests.csv).
  WHITELIST_ROLE_ID             — role given on approval and taken on deletion (0 = off).
                                  `/whitelistadd [member]` gives it, `/whitelistremove` takes
                                  it, `/whitelistrolesync` gives it to everyone already approved.
"""
from __future__ import annotations

import asyncio
import csv
import datetime
import sqlite3
import uuid
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

import cards
import roles
import sftp_client

_DEFAULT_CSV = "whitelist_requests.csv"

CLEAR_CONFIRM = "CLEAR WHITELIST"

_CSV_HEADERS = ["Timestamp", "Username", "Password", "Discord Username", "SteamID",
                "Code", "withCharacterLore", "isWhitelisted", "Whitelisted By", "Notes",
                "request_id", "discord_id"]

_APPLY_CUSTOM_ID = "whitelist:apply"


def _validate_steam_id(value: str) -> str | None:
    """Return an error message if `value` isn't a valid SteamID64, else None.

    A SteamID64 is a 17-digit decimal number. (The leading digits vary — not all
    accounts share the same prefix — so we only enforce length + digits.)
    """
    sid = (value or "").strip()
    if not sid:
        return "SteamID is required."
    if not sid.isdigit():
        return f"SteamID must contain only numbers — `{sid}` has other characters."
    if len(sid) != 17:
        return f"SteamID must be exactly 17 digits — `{sid}` has {len(sid)}."
    return None


def _fmt_last_connection(value) -> str:
    """PZ stores lastConnection as text ("dd-MM-yy HH:mm:ss") or epoch ms; show it as-is or as <t:>."""
    if value in (None, ""):
        return "never"
    try:
        n = int(float(value))
    except (TypeError, ValueError):
        return str(value)
    if n > 10**11:          # epoch milliseconds
        n //= 1000
    return f"<t:{n}:R>" if n > 0 else "never"


def account_status_fields(request: dict, account: dict | None, server_online: bool | None,
                          online_names, linked_name: str | None,
                          username_holder: int | None) -> list:
    """(name, value) rows for the Check Status reply. Pure: no Discord or SFTP.

    `account` is the server whitelist row (None if not found), `online_names`
    the players the bot last saw online, `linked_name` the PZ name the
    requester is linked to, `username_holder` the Discord id linked to this
    username (None if nobody).
    """
    username = request.get("Username", "")
    approved = (request.get("isWhitelisted", "") or "").strip().lower() == "true"
    notes = (request.get("Notes", "") or "").strip()
    if approved:
        card = f"\u2705 Approved by {request.get('Whitelisted By') or '?'}"
    elif notes:
        card = f"\u274c Denied / deleted — {notes}"
    else:
        card = "\u23f3 Pending"
    rows = [("Request", card)]

    if account is None:
        rows.append(("Server whitelist", "\u274c No account with this username on the server"))
    else:
        lines = [f"\u2705 `{account.get('username')}`"]
        sid = account.get("steamid") or ""
        want = (request.get("SteamID") or "").strip()
        if sid:
            lines.append(f"SteamID `{sid}`" + ("" if not want or sid == want else f" (request has `{want}`)"))
        else:
            never = "lastConnection" in account and _fmt_last_connection(account.get("lastConnection")) == "never"
            # PZ fills the whitelist row's SteamID at the account's first login.
            lines.append("SteamID: not bound yet (PZ binds it at the first login)" if never
                         else "SteamID: \u26a0\ufe0f not bound")
        role = account.get("role")
        if str(role).isdigit():
            lines.append("Access: " + ("Admin" if int(role) >= 7 else f"Player (level {role})"))
        if account.get("banned") not in (None, "", 0, "0", False, "false"):
            lines.append("\u26d4 **Banned**")
        if "lastConnection" in account:
            lines.append(f"Last connection: {_fmt_last_connection(account.get('lastConnection'))}")
        rows.append(("Server whitelist", "\n".join(lines)))

    names = {n.lower() for n in (online_names or ())}
    if server_online is False:
        rows.append(("Online", "Server is offline"))
    else:
        rows.append(("Online", "\U0001f7e2 In game now" if username.lower() in names else "\u26aa Not in game"))

    if linked_name and linked_name.lower() == username.lower():
        link = f"\U0001f517 Linked to **{linked_name}**"
    elif linked_name:
        link = f"\u26a0\ufe0f Requester is linked to **{linked_name}**, not this username"
    else:
        link = "Requester is not linked"
    if username_holder is not None and not (linked_name and linked_name.lower() == username.lower()):
        link += f"\n\u26a0\ufe0f **{username}** is linked to <@{username_holder}>"
    rows.append(("Discord link", link))
    return rows


def is_pending(row: dict) -> bool:
    """A request still waiting for staff: never acted on. Not whitelisted, no
    decision note (deny / delete / cancel write one into Notes), and never
    approved (approval records `Code` and `Whitelisted By`; a deleted account
    keeps them, so it never reads as pending even with a blank reason)."""
    def get(key):
        return (row.get(key, "") or "").strip()
    whitelisted = get("isWhitelisted").lower() == "true"
    return not whitelisted and not get("Notes") and not get("Code") and not get("Whitelisted By")


def _is_whitelisted(row: dict) -> bool:
    return (row.get("isWhitelisted", "false") or "false").strip().lower() == "true"


def whitelisted_requesters(rows: list) -> list:
    """Discord ids of everyone whose request is approved and not deleted (once each)."""
    out = []
    for row in rows:
        did = str(row.get("discord_id", "") or "").strip()
        if _is_whitelisted(row) and did.isdigit() and did not in out:
            out.append(did)
    return out


def accounts_to_remove(rows: list, server_rows: list | None) -> tuple[list, list]:
    """The server accounts the bot gave this season: approved requests (once per
    username, any case). `server_rows` is the server whitelist ({username, steamid,
    role}) or None when it couldn't be read. A known account whose access level is
    above player (role > 2) is staff and kept; with the server list read, an
    account no longer on it is skipped.
    -> ([(username, steamid)] to remove, [usernames kept as staff])."""
    server = None if server_rows is None else {
        (r.get("username") or "").strip().lower(): r for r in server_rows}
    remove, staff, seen = [], [], set()
    for row in rows:
        name = (row.get("Username", "") or "").strip()
        key = name.lower()
        if not name or key in seen or (row.get("isWhitelisted", "") or "").strip().lower() != "true":
            continue
        seen.add(key)
        steam = (row.get("SteamID", "") or "").strip()
        if server is not None:
            account = server.get(key)
            if account is None:
                continue
            try:
                level = int(account.get("role") if account.get("role") is not None else 2)
            except (TypeError, ValueError):
                level = 2
            if level > 2:
                staff.append(name)
                continue
            steam = (account.get("steamid") or "").strip() or steam
        remove.append((name, steam))
    return remove, staff


def requester_for_username(rows: list, username: str) -> str:
    """The Discord id of whoever requested `username` (the latest such request), or ""."""
    name = (username or "").strip().lower()
    for row in reversed(rows):
        did = str(row.get("discord_id", "") or "").strip()
        if (row.get("Username", "") or "").strip().lower() == name and did.isdigit():
            return did
    return ""


def find_pending_request(rows: list, discord_id: str, discord_name: str = "") -> dict | None:
    """The requester's request still waiting for staff, newest first, or None.
    Matched on the Discord id; rows from before `discord_id` was stored fall
    back to the Discord username."""
    for row in reversed(rows):
        if is_pending(row) and request_belongs_to(row, discord_id, discord_name):
            return row
    return None


def request_belongs_to(row: dict, discord_id, discord_name: str = "") -> bool:
    """Is this request row this Discord user's? By `discord_id`; rows from before
    it was stored (no id) by the Discord username."""
    rid = (row.get("discord_id", "") or "").strip()
    if rid:
        return rid == str(discord_id or "")
    return bool(discord_name) and (row.get("Discord Username", "") or "").strip() == discord_name


def pending_message(row: dict) -> str:
    """What a requester is told when they already have a request waiting."""
    when = (row.get("Timestamp", "") or "").strip()
    name = (row.get("Username", "") or "").strip()
    detail = ", ".join(p for p in (f"sent {when}" if when else "",
                                   f"username `{name}`" if name else "") if p)
    return ("⏳ Your whitelist request is still pending approval"
            + (f" ({detail})" if detail else "")
            + ". Please wait for staff to review it; you'll get a DM once it's decided. "
              "You can't send another request until then. If it should no longer count, ask an admin.")


# The channels a newly approved player is asked to read (user, 2026-10-25).
WELCOME_LINKS = (
    ("\U0001f4dc", "Rules", "https://discord.com/channels/1541725057938882600/1541725891053363220"),
    ("\U0001f9e9", "Modlist", "https://discord.com/channels/1541725057938882600/1541726944368926720"),
    ("\U0001f4d8", "Guides", "https://discord.com/channels/1541725057938882600/1563847420364984340"),
)


def approval_message(display_name: str, username: str, steam_id: str) -> str:
    """The approval DM: login details, the channels to read, and the local-load note."""
    links = "\n".join(f"{emoji} [{label}]({url})" for emoji, label, url in WELCOME_LINKS)
    return (
        f"Hey {display_name}, your whitelist request for **PZ Tambayan** has been **approved**! \U0001f389\n"
        "Welcome to the barangay.\n\n"
        "**Your login**\n"
        f"Username: `{username}`\n"
        f"SteamID: `{steam_id}`\n\n"
        "**Before you join**\n"
        "Please read these channels first so you know the server rules and guidelines:\n"
        f"{links}\n\n"
        "**Heads up:** some mods have to be loaded locally first, then Project Zomboid restarted, "
        "before you join. Tomb's body mod is one of them.\n\n"
        "See you in the apocalypse! \U0001f9df"
    )


def linked_message(pz_username: str) -> str:
    """What a requester is told when their Discord account is already linked to an
    in-game account (approval links them, as /linkme would)."""
    return (f"\U0001f517 Your Discord account is already linked to the in-game account **{pz_username}**, "
            "so you can't send another whitelist request. If that account was deleted, reset or "
            "renamed, ask an admin to unlink you (`/unlinkname`), then apply again.")


class WhitelistModal(discord.ui.Modal, title="Whitelist Request"):
    """The form a user fills in to request whitelist access."""

    username = discord.ui.TextInput(
        label="Username",
        placeholder="Your in-game username",
        required=True,
        max_length=64,
    )
    password = discord.ui.TextInput(
        label="Password",
        placeholder="Your account password",
        required=True,
        max_length=128,
    )
    steam_id = discord.ui.TextInput(
        label="SteamID",
        placeholder="Your 17-digit SteamID64",
        required=True,
        max_length=32,
    )

    def __init__(self, cog: "WhitelistCog"):
        super().__init__()
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction) -> None:
        error = _validate_steam_id(self.steam_id.value)
        if error:
            await interaction.response.send_message(f"\u274c {error}", ephemeral=True)
            return
        await self.cog.handle_request(
            interaction,
            username=self.username.value.strip(),
            password=self.password.value.strip(),
            steam_id=self.steam_id.value.strip(),
        )


_APPLY_TEXT = ("Click the button below to request for server whitelisting.\n"
               "You will be asked for a `username`, `password`, and `Steam ID`.")


class _ApplyRow(discord.ui.ActionRow):
    """The "Apply for Whitelist" button (its row lives inside the panel card)."""

    def __init__(self, cog: "WhitelistCog"):
        super().__init__()
        self.cog = cog

    @discord.ui.button(
        label="Apply for Whitelist",
        style=discord.ButtonStyle.green,
        emoji="\U0001f4dd",  # \U0001f4dd
        custom_id=_APPLY_CUSTOM_ID,
    )
    async def apply_button(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        # Linked to an in-game account, or a request still pending: say so instead of the form.
        refusal = self.cog.refusal_for(interaction.user)
        if refusal:
            await interaction.response.send_message(refusal, ephemeral=True)
            return
        await interaction.response.send_modal(WhitelistModal(self.cog))


class WhitelistView(discord.ui.LayoutView):
    """Persistent whitelist panel: the text and the "Apply" button in one card."""

    def __init__(self, cog: "WhitelistCog"):
        super().__init__(timeout=None)
        self.cog = cog
        self.add_item(cards.card(title="\U0001f4dd Whitelist Application", description=_APPLY_TEXT,
                                 footer="PZ Tambayan \u2022 Whitelist Request",
                                 colour=discord.Colour.green(), rows=[_ApplyRow(cog)]))


class DenyReasonModal(discord.ui.Modal, title="Deny Whitelist Request"):
    """Asks the approving admin why a request is being denied."""

    reason = discord.ui.TextInput(
        label="Reason for denial",
        style=discord.TextStyle.paragraph,
        placeholder="Why is this request being denied?",
        required=True,
        max_length=1024,
    )

    def __init__(self, cog: "WhitelistCog", request_id: str, message: discord.Message):
        super().__init__()
        self.cog = cog
        self.request_id = request_id
        self.message = message

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.complete_denial(
            interaction, self.request_id, self.message, self.reason.value.strip())


class WhitelistApprovalView(discord.ui.LayoutView):
    """Persistent Approve/Deny buttons for one request, inside the request card.

    The `custom_id`s encode the request id so the same buttons keep working
    after a bot restart (the view is re-registered from the CSV on startup,
    without the card text: only the buttons matter for that).
    """

    def __init__(self, cog: "WhitelistCog", request_id: str, embed: discord.Embed | None = None):
        super().__init__(timeout=None)
        self.cog = cog
        self.request_id = request_id

        approve = discord.ui.Button(
            label="Approve",
            style=discord.ButtonStyle.green,
            emoji="\u2705",
            custom_id=f"whitelist:approve:{request_id}",
        )
        approve.callback = self.approve

        deny = discord.ui.Button(
            label="Deny",
            style=discord.ButtonStyle.red,
            emoji="\u274c",
            custom_id=f"whitelist:deny:{request_id}",
        )
        deny.callback = self.deny
        _add_card(self, embed, [approve, deny])

    async def approve(self, interaction: discord.Interaction) -> None:
        await self.cog.approve_request(interaction, self.request_id)

    async def deny(self, interaction: discord.Interaction) -> None:
        await self.cog.deny_request(interaction, self.request_id)


class WhitelistManageView(discord.ui.LayoutView):
    """Persistent buttons inside an approved request's card.

    The Delete button keeps its old custom_id, so cards posted before the other
    buttons existed still work (they only show Delete until they're updated).
    """

    def __init__(self, cog: "WhitelistCog", request_id: str, embed: discord.Embed | None = None):
        super().__init__(timeout=None)
        self.cog = cog
        self.request_id = request_id
        row = []
        for label, style, emoji, action, callback in (
            ("Change Username", discord.ButtonStyle.blurple, "\u270f\ufe0f", "rename", self.rename),
            ("Change Password", discord.ButtonStyle.blurple, "\U0001f511", "password", self.password),
            ("Check Status", discord.ButtonStyle.grey, "\U0001f50e", "status", self.status),
            ("Delete Account", discord.ButtonStyle.red, "\U0001f5d1\ufe0f", "delete", self.delete),
        ):
            button = discord.ui.Button(label=label, style=style, emoji=emoji,
                                       custom_id=f"whitelist:{action}:{request_id}")
            button.callback = callback
            row.append(button)
        _add_card(self, embed, row)

    async def rename(self, interaction: discord.Interaction) -> None:
        await self.cog.open_rename(interaction, self.request_id)

    async def password(self, interaction: discord.Interaction) -> None:
        await self.cog.open_password(interaction, self.request_id)

    async def status(self, interaction: discord.Interaction) -> None:
        await self.cog.show_status(interaction, self.request_id)

    async def delete(self, interaction: discord.Interaction) -> None:
        await self.cog.delete_request(interaction, self.request_id)


def _add_card(view: discord.ui.LayoutView, embed: discord.Embed | None, row: list) -> None:
    """The request card with `row` inside it, or (re-registering on startup) the buttons alone."""
    if embed is None:
        view.add_item(discord.ui.ActionRow(*row))
    else:
        view.add_item(cards.from_embed(embed, rows=[row]))


class RenameModal(discord.ui.Modal, title="Change Username"):
    """New username for an approved account (re-created under the new name)."""

    new_username = discord.ui.TextInput(
        label="New username (old character is NOT kept)",
        placeholder="PZ saves characters per username",
        required=True,
        max_length=64,
    )
    password = discord.ui.TextInput(
        label="Password for the new account",
        required=True,
        max_length=128,
    )

    def __init__(self, cog: "WhitelistCog", request_id: str, message: discord.Message,
                 username: str, password: str):
        super().__init__()
        self.cog = cog
        self.request_id = request_id
        self.message = message
        self.new_username.default = username
        self.password.default = password or None

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.complete_rename(interaction, self.request_id, self.message,
                                       self.new_username.value.strip(), self.password.value.strip())


class PasswordModal(discord.ui.Modal, title="Change Password"):
    """New password for an approved account."""

    new_password = discord.ui.TextInput(
        label="New password",
        required=True,
        max_length=128,
    )

    def __init__(self, cog: "WhitelistCog", request_id: str, message: discord.Message):
        super().__init__()
        self.cog = cog
        self.request_id = request_id
        self.message = message

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.complete_password(interaction, self.request_id, self.message,
                                         self.new_password.value.strip())


class DeleteReasonModal(discord.ui.Modal, title="Delete Whitelist Account"):
    """Asks the admin why the approved account is being deleted."""

    reason = discord.ui.TextInput(
        label="Reason for deletion",
        style=discord.TextStyle.paragraph,
        placeholder="Why is this account being deleted?",
        required=True,
        max_length=1024,
    )

    def __init__(self, cog: "WhitelistCog", request_id: str, message: discord.Message):
        super().__init__()
        self.cog = cog
        self.request_id = request_id
        self.message = message

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.complete_deletion(
            interaction, self.request_id, self.message, self.reason.value.strip())


class WhitelistCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._channel_id = int(getattr(bot.config, "WHITELIST_CHANNEL_ID", 0) or 0)
        self._approval_channel_id = int(getattr(bot.config, "WHITELIST_APPROVAL_CHANNEL_ID", 0) or 0)
        self._role_id = int(getattr(bot.config, "WHITELIST_ROLE_ID", 0) or 0)

        csv_path = getattr(bot.config, "WHITELIST_CSV_PATH", "") or _DEFAULT_CSV
        self._csv_path = Path(csv_path)
        if not self._csv_path.is_absolute():
            self._csv_path = Path(__file__).parent / self._csv_path

        self._migrate_csv()
        # Serialises "is one pending? -> save" so two forms sent at once save one request.
        self._submit_lock = asyncio.Lock()

        # Persistent "Apply" view — re-registered on every startup so the button
        # keeps working across restarts (the message itself persists in Discord).
        self.view = WhitelistView(self)
        bot.add_view(self.view)

        # Re-register persistent views (Approve/Deny + Delete) so their buttons
        # survive a restart too.
        self._register_views()

        print(f"[Whitelist] channel={self._channel_id or 'unset'} "
              f"approval={self._approval_channel_id or 'unset'} "
              f"role={self._role_id or 'off'} "
              f"csv={self._csv_path}")

    # ---- helpers -------------------------------------------------------------

    def _channel(self):
        if self._channel_id:
            return self.bot.get_channel(self._channel_id)
        return None

    def _approval_channel(self):
        if self._approval_channel_id:
            return self.bot.get_channel(self._approval_channel_id)
        return None

    def _is_admin(self, interaction: discord.Interaction) -> bool:
        if interaction.guild is None:
            return False
        role = discord.utils.get(interaction.guild.roles, name=self.bot.config.DEFAULT_ROLE)
        return role is not None and role in interaction.user.roles

    # ---- CSV -------------------------------------------------------------

    def _migrate_csv(self) -> None:
        """Migrate an older CSV to the current column format (in place)."""
        if not self._csv_path.is_file():
            return
        try:
            if self._csv_path.stat().st_size == 0:
                return
        except OSError:
            return
        with self._csv_path.open("r", newline="", encoding="utf-8-sig") as fh:
            header = fh.readline().strip().lower()
        if "withcharacterlore" in header and "discord_id" in header:
            return  # already in the current format

        rows = self._read_csv()
        migrated = []
        for row in rows:
            # Case-insensitive field access (handles old lowercase + title-case).
            get = lambda *keys: next((row[k] for k in keys if k in row), "")
            status = get("status").strip().lower()
            migrated.append({
                "Timestamp": get("Timestamp", "timestamp"),
                "Username": get("Username", "username"),
                "Password": get("Password", "password"),
                "Discord Username": get("Discord Username", "discord_username"),
                "SteamID": get("SteamID", "steam_id"),
                "Code": get("Code"),
                "withCharacterLore": get("withCharacterLore"),
                "isWhitelisted": get("isWhitelisted") or ("true" if status == "approved" else "false"),
                "Whitelisted By": get("Whitelisted By"),
                "Notes": get("Notes", "reason"),
                "request_id": get("request_id"),
                "discord_id": get("discord_id"),
            })
        self._write_csv(migrated)
        print(f"[Whitelist] Migrated CSV {self._csv_path} to the current column format "
              f"({len(migrated)} row(s)).")

    def _read_csv(self) -> list:
        if not self._csv_path.is_file():
            return []
        try:
            with self._csv_path.open("r", newline="", encoding="utf-8") as fh:
                return list(csv.DictReader(fh))
        except OSError as e:
            print(f"[Whitelist] Failed to read CSV {self._csv_path}: {e}")
            return []

    def _write_csv(self, rows: list) -> None:
        self._csv_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with self._csv_path.open("w", newline="", encoding="utf-8") as fh:
                # extrasaction="ignore": an old or hand-edited row's stray columns don't stop the write
                writer = csv.DictWriter(fh, fieldnames=_CSV_HEADERS, extrasaction="ignore")
                writer.writeheader()
                writer.writerows(rows)
        except OSError as e:
            print(f"[Whitelist] Failed to write CSV {self._csv_path}: {e}")

    def _append_csv(self, row: dict) -> None:
        self._csv_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            needs_header = (not self._csv_path.is_file()
                            or self._csv_path.stat().st_size == 0)
        except OSError:
            needs_header = True
        try:
            with self._csv_path.open("a", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(fh, fieldnames=_CSV_HEADERS)
                if needs_header:
                    writer.writeheader()
                writer.writerow(row)
        except OSError as e:
            print(f"[Whitelist] Failed to write CSV {self._csv_path}: {e}")

    def _update_csv_row(self, request_id: str, updates: dict) -> None:
        """Update one CSV row (matched by its internal `request_id`)."""
        rows = self._read_csv()
        for row in rows:
            if row.get("request_id") == request_id:
                for key, value in updates.items():
                    row[key] = value
                break
        self._write_csv(rows)

    def _lookup_request(self, request_id: str) -> dict | None:
        for row in self._read_csv():
            if row.get("request_id") == request_id:
                return row
        return None

    def _register_views(self) -> None:
        """Re-register persistent views (Approve/Deny for pending, management for approved)."""
        pending = 0
        approved = 0
        for row in self._read_csv():
            rid = row.get("request_id", "")
            if not rid:
                continue
            whitelisted = (row.get("isWhitelisted", "false") or "false").strip().lower() == "true"
            if whitelisted:
                self.bot.add_view(WhitelistManageView(self, rid))
                approved += 1
            elif is_pending(row):
                self.bot.add_view(WhitelistApprovalView(self, rid))
                pending += 1
        if pending or approved:
            print(f"[Whitelist] Re-registered {pending} pending + {approved} approved view(s).")

    # ---- submitter fetch -----------------------------------------------------

    async def _fetch_submitter(self, discord_id: str) -> discord.User | None:
        if not discord_id:
            return None
        try:
            uid = int(discord_id)
        except (TypeError, ValueError):
            return None
        user = self.bot.get_user(uid)
        if user is None:
            try:
                user = await self.bot.fetch_user(uid)
            except discord.HTTPException as e:
                print(f"[Whitelist] Could not fetch submitter {discord_id}: {e}")
                return None
        return user

    # ---- approval message --------------------------------------------------

    def _request_embed(self, request: dict, submitter: discord.User | None) -> discord.Embed:
        discord_name = request.get("Discord Username", "")
        if submitter is not None:
            desc = f"Submitted by **{submitter.mention}** (`{submitter.name}`)."
        else:
            desc = f"Submitted by **{discord_name}**."
        embed = discord.Embed(
            title="\U0001f4dd New Whitelist Request",
            description=desc,
            colour=discord.Colour.green(),
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        embed.add_field(name="Username", value=f"`{request.get('Username', '')}`", inline=False)
        embed.add_field(name="Password", value=f"`{request.get('Password', '')}`", inline=False)
        embed.add_field(name="SteamID", value=f"`{request.get('SteamID', '')}`", inline=False)
        if request.get("withCharacterLore"):  # requests from before the question was dropped
            embed.add_field(name="Character Lore", value=request["withCharacterLore"], inline=False)
        embed.add_field(name="Submitted at", value=request.get("Timestamp", ""), inline=False)
        embed.set_footer(text="Approve to add to the server whitelist, or Deny with a reason.")
        return embed

    async def _finalize_approval(self, message, request: dict, admin: discord.User,
                                 status: str, reason: str = "") -> None:
        """Edit the approval message to show the decision and update the buttons."""
        if message is None:
            return
        submitter = await self._fetch_submitter(request.get("discord_id", ""))
        embed = self._request_embed(request, submitter)
        row = None
        if status == "approved":
            embed.add_field(name="Status", value=f"\u2705 Approved by {admin.mention}", inline=False)
            embed.colour = discord.Colour.green()
            # Keep the management buttons (rename, password, status, delete).
            row = "manage"
        elif status == "denied":
            value = f"\u274c Denied by {admin.mention}"
            if reason:
                value += f" — {reason}"
            embed.add_field(name="Status", value=value, inline=False)
            embed.colour = discord.Colour.red()
        elif status == "deleted":
            value = f"\U0001f5d1\ufe0f Deleted by {admin.mention}"
            if reason:
                value += f" — {reason}"
            embed.add_field(name="Status", value=value, inline=False)
            embed.colour = discord.Colour.dark_grey()
        if row == "manage":
            view = WhitelistManageView(self, request.get("request_id", ""), embed)
        else:
            view = cards.CardView(cards.from_embed(embed))
        await cards.edit_card(message, view, "Whitelist")

    # ---- requester DMs ------------------------------------------------------

    async def _dm_submitter(self, submitter: discord.User, embed: discord.Embed) -> None:
        """DM the requester; log (don't raise) if their DMs can't be reached."""
        try:
            await submitter.send(embed=embed)
        except discord.HTTPException as e:
            print(f"[Whitelist] Could not DM {submitter} (id={submitter.id}): {e}")

    async def _send_approval_dm(self, submitter: discord.User, username: str, steam_id: str) -> None:
        """Welcome the requester now that they've been whitelisted."""
        embed = discord.Embed(
            title="\u2705 Whitelist Approved",
            description=approval_message(submitter.display_name, username, steam_id),
            colour=discord.Colour.green(),
        )
        await self._dm_submitter(submitter, embed)

    async def _send_denial_dm(self, submitter: discord.User, reason: str) -> None:
        """Tell the requester their request was denied, and why."""
        embed = discord.Embed(
            title="\u274c Whitelist Denied",
            description=(
                f"Hey {submitter.display_name}, your whitelist request for "
                f"**PZ Tambayan** was **denied**.\n\n"
                f"**Reason:** {reason}\n\n"
                f"If you believe this was a mistake, please reach out to an admin."
            ),
            colour=discord.Colour.red(),
        )
        await self._dm_submitter(submitter, embed)

    # ---- RCON whitelist -----------------------------------------------------

    async def _add_whitelist_user_rcon(self, username: str, password: str, steam_id: str) -> tuple[str, str]:
        """Add a whitelist account + bind its SteamID over RCON.

        Uses the server's own `adduser` command (which hashes the password
        correctly server-side) and `addSteamID` to lock the account to a single
        SteamID. Returns `(error, rcon_command)` — `error` is "" on success,
        `rcon_command` is the command line(s) actually sent (stored in `Code`).
        """
        rcon = self.bot.rcon
        u = username.replace('"', "").strip()
        p = password.replace('"', "").strip()
        s = steam_id.replace('"', "").strip()

        if not await asyncio.to_thread(rcon.is_server_online):
            detail = getattr(rcon, "last_error", "") or "connection failed"
            return f"server is offline / RCON unreachable — {detail}", ""

        cmds = []
        cmd1 = f'adduser "{u}" "{p}"'
        cmds.append(cmd1)
        resp = await rcon.send_command(cmd1)
        if resp is not None:
            low = resp.lower()
            if "already" in low or "exist" in low:
                # Account already exists (e.g. re-application) — don't abort;
                # still bind the SteamID below.
                print(f"[Whitelist] adduser: account already exists ({resp.strip()!r}); "
                      f"continuing to addSteamID")
            elif "created" in low or "added" in low:
                print(f"[Whitelist] adduser: {resp.strip()!r}")
            else:
                # Anything else is a genuine failure — surface the exact message.
                return f"`adduser` failed: {resp.strip()}", "; ".join(cmds)
        elif rcon.last_error:
            return f"`adduser` failed: {rcon.last_error}", "; ".join(cmds)

        if s:
            cmd2 = f'addSteamID "{s}"'
            cmds.append(cmd2)
            resp2 = await rcon.send_command(cmd2)
            # Logged raw: the server's whitelist row only gets its SteamID at the
            # account's first login, so this reply is the only trace of the call.
            print(f"[Whitelist] addSteamID {s} -> {resp2!r} (error: {rcon.last_error or '-'})")
            if resp2 is not None:
                low2 = resp2.lower()
                if "already" in low2 or "exist" in low2:
                    print(f"[Whitelist] addSteamID: already whitelisted ({resp2.strip()!r})")
                elif "added" in low2 or "created" in low2:
                    print(f"[Whitelist] addSteamID: {resp2.strip()!r}")
                else:
                    return f"account added, but `addSteamID` failed: {resp2.strip()}", "; ".join(cmds)
            elif rcon.last_error:
                return f"account added, but `addSteamID` failed: {rcon.last_error}", "; ".join(cmds)

        return "", "; ".join(cmds)

    async def _remove_whitelist_user_rcon(self, username: str, steam_id: str) -> tuple[str, str]:
        """Remove a whitelist account + its SteamID over RCON.

        Returns `(error, rcon_command)` — `error` is "" on success.
        """
        rcon = self.bot.rcon
        u = username.replace('"', "").strip()
        s = steam_id.replace('"', "").strip()

        if not await asyncio.to_thread(rcon.is_server_online):
            detail = getattr(rcon, "last_error", "") or "connection failed"
            return f"server is offline / RCON unreachable — {detail}", ""

        cmds = []
        cmd1 = f'removeuser "{u}"'
        cmds.append(cmd1)
        resp = await rcon.send_command(cmd1)
        if resp is not None:
            print(f"[Whitelist] removeuser resp: {resp!r}")
        elif rcon.last_error:
            return f"`removeuser` failed: {rcon.last_error}", "; ".join(cmds)

        if s:
            cmd2 = f'removeSteamID "{s}"'
            cmds.append(cmd2)
            resp2 = await rcon.send_command(cmd2)
            if resp2 is not None:
                print(f"[Whitelist] removeSteamID resp: {resp2!r}")
            elif rcon.last_error:
                return f"account removed, but `removeSteamID` failed: {rcon.last_error}", "; ".join(cmds)

        return "", "; ".join(cmds)

    async def _read_server_whitelist(self) -> list:
        """Read the server's `whitelist` table (username/steamid/role) over SFTP.

        Returns a list of dicts `{username, steamid, role}`. `role` is the PZ
        access level (7 = admin, 2 = player).
        """
        sftp = sftp_client.get()
        db = getattr(self.bot.config, "SFTP_SERVER_DB", "") or "/server-data/db/pzserver.db"
        try:
            data = await sftp.read_bytes(db)
        except sftp_client.SftpError as e:
            print(f"[Whitelist] Cannot read whitelist DB {db}: {e}")
            return []
        rows: list = []
        try:
            conn = sqlite3.connect(":memory:")
            conn.deserialize(data)
            conn.row_factory = sqlite3.Row
            for r in conn.execute("SELECT username, steamid, role FROM whitelist"):
                rows.append({
                    "username": (r["username"] or "").strip(),
                    "steamid": (r["steamid"] or "").strip() if r["steamid"] is not None else "",
                    "role": r["role"] if r["role"] is not None else 2,
                })
            conn.close()
        except Exception as e:
            print(f"[Whitelist] Failed to parse whitelist table: {e}")
        return rows

    async def _server_account(self, username: str) -> tuple[dict | None, str]:
        """The server whitelist row for `username` (case-insensitive) with every
        column the table has (lastConnection, banned, ... vary by build).
        Returns (row or None, error)."""
        sftp = sftp_client.get()
        db = getattr(self.bot.config, "SFTP_SERVER_DB", "") or "/server-data/db/pzserver.db"
        try:
            data = await sftp.read_bytes(db)
        except sftp_client.SftpError as e:
            return None, f"can't read the server database: {e}"
        try:
            conn = sqlite3.connect(":memory:")
            conn.deserialize(data)
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT * FROM whitelist WHERE lower(username) = lower(?)",
                               ((username or "").strip(),)).fetchone()
            result = {k: row[k] for k in row.keys() if k.lower() not in ("password", "encryptedpwd")} \
                if row else None
            conn.close()
            return result, ""
        except Exception as e:
            return None, f"can't parse the server database: {e}"

    async def _lookup_user(self, username: str) -> dict | None:
        for row in await self._read_server_whitelist():
            if row["username"].lower() == (username or "").strip().lower():
                return row
        return None

    async def _modify_whitelist_user_rcon(self, username: str, steam_id: str,
                                          new_username: str = "", new_password: str = "",
                                          new_steam_id: str = "",
                                          old_password: str = "") -> tuple[str, str]:
        """Modify a whitelist account over RCON.

        `username` + `steam_id` identify the account; pass the field(s) to change
        as `new_username` / `new_password` / `new_steam_id` (empty = unchanged).
        A rename or password change is a remove-then-re-add (``adduser`` won't
        overwrite, and the stored password is a one-way hash). A rename to a
        different name adds the new account before removing the old one, so a
        failed `adduser` leaves the old account as it was. A password change on
        the same name must remove first; if `adduser` then fails and
        `old_password` is known, the old account is put back. Returns
        `(error, rcon_commands)`.
        """
        rcon = self.bot.rcon
        if not await asyncio.to_thread(rcon.is_server_online):
            detail = getattr(rcon, "last_error", "") or "connection failed"
            return f"server is offline / RCON unreachable — {detail}", ""

        old_u = username.replace('"', "").strip()
        old_s = (steam_id or "").replace('"', "").strip()
        new_u = (new_username or username).replace('"', "").strip()
        new_s = (new_steam_id or steam_id or "").replace('"', "").strip()
        new_p = (new_password or "").replace('"', "").strip()

        rename = bool(new_username) and new_u != old_u
        repass = bool(new_password)

        cmds: list = []
        if rename or repass:
            if rename and not new_p:
                return ("changing the username requires a new password — the stored "
                        "password is hashed and can't be reused", "")
            # Same name (password or letter-case change): remove first.
            remove_first = bool(old_u) and new_u.lower() == old_u.lower()
            if remove_first:
                cmds.append(f'removeuser "{old_u}"')
                await rcon.send_command(cmds[-1])
            cmds.append(f'adduser "{new_u}" "{new_p}"')
            resp = await rcon.send_command(cmds[-1])
            failure = ""
            if resp is not None:
                low = resp.lower()
                if not ("created" in low or "added" in low):
                    failure = resp.strip()
            elif rcon.last_error:
                failure = rcon.last_error
            if failure:
                if remove_first:
                    old_p = (old_password or "").replace('"', "").strip()
                    if old_p:
                        cmds.append(f'adduser "{old_u}" "<old password>"')
                        await rcon.send_command(f'adduser "{old_u}" "{old_p}"')
                        if old_s:
                            cmds.append(f'addSteamID "{old_s}"')
                            await rcon.send_command(cmds[-1])
                        failure += " (the old account was restored)"
                    else:
                        failure += f" (the old account `{old_u}` was removed; re-add it with /whitelistadd)"
                return f"`adduser` failed: {failure}", "; ".join(cmds)
            if old_u and not remove_first:
                cmds.append(f'removeuser "{old_u}"')
                await rcon.send_command(cmds[-1])

        # SteamID: after a rename/repass the re-created account is unbound, so
        # (re)bind it; for a pure SteamID change swap old -> new.
        if rename or repass:
            if new_s:
                cmds.append(f'addSteamID "{new_s}"')
                await rcon.send_command(cmds[-1])
        elif new_s and new_s != old_s:
            if old_s:
                cmds.append(f'removeSteamID "{old_s}"')
                await rcon.send_command(cmds[-1])
            cmds.append(f'addSteamID "{new_s}"')
            await rcon.send_command(cmds[-1])

        return "", "; ".join(cmds)

    # ---- request handling ----------------------------------------------------

    async def handle_request(self, interaction: discord.Interaction,
                             username: str, password: str, steam_id: str,
                             character_lore: str = "") -> None:
        """Persist the request to CSV and forward it to the approval channel.
        Refused while the requester's Discord account is linked to an in-game
        account, or a request of theirs is still pending (the form may have been
        opened before). The check and the save share one lock."""
        user = interaction.user
        async with self._submit_lock:
            refusal = self.refusal_for(user)
            if refusal:
                await interaction.response.send_message(refusal, ephemeral=True)
                print(f"[Whitelist] Request from {user} refused: linked or one still pending.")
                return
            await self._save_request(interaction, username, password, steam_id, character_lore)

    def refusal_for(self, user) -> str | None:
        """Why this user can't send a whitelist request now, or None: their Discord
        account is linked to an in-game account, or a request of theirs is pending."""
        linked = self.linked_username_for(user)
        if linked:
            return linked_message(linked)
        pending = self.pending_request_for(user)
        if pending is not None:
            return pending_message(pending)
        return None

    def pending_request_for(self, user) -> dict | None:
        """The user's whitelist request still waiting for staff, or None."""
        return find_pending_request(self._read_csv(), str(getattr(user, "id", "")), str(user))

    def linked_username_for(self, user) -> str | None:
        """The in-game username this Discord user is linked to (RankSync), or None.
        Links come from approval (as /linkme would) and go with an admin's /unlinkname.
        Without RankSync loaded nobody counts as linked."""
        rank_cog = self.bot.get_cog("RankSync") if hasattr(self.bot, "get_cog") else None
        if rank_cog is None or not hasattr(rank_cog, "pz_username_for_discord_id"):
            return None
        try:
            name = rank_cog.pz_username_for_discord_id(getattr(user, "id", ""))
        except Exception as e:
            print(f"[Whitelist] Link lookup failed for {user}: {e}")
            return None
        return (str(name).strip() or None) if name else None

    async def _save_request(self, interaction: discord.Interaction, username: str, password: str,
                            steam_id: str, character_lore: str) -> None:
        now = datetime.datetime.now(datetime.timezone.utc)
        timestamp = now.strftime("%Y-%m-%d %H:%M:%S UTC")
        user = interaction.user
        request_id = uuid.uuid4().hex

        row = {
            "Timestamp": timestamp,
            "Username": username,
            "Password": password,
            "Discord Username": str(user),
            "SteamID": steam_id,
            "Code": "",
            "withCharacterLore": character_lore,
            "isWhitelisted": "false",
            "Whitelisted By": "",
            "Notes": "",
            "request_id": request_id,
            "discord_id": str(user.id),
        }
        self._append_csv(row)

        channel = self._approval_channel()
        if channel is None:
            print("[Whitelist] Approval channel not configured/found; request saved to CSV only.")
        elif not self.bot.features.is_enabled("whitelist"):
            print("[Whitelist] Whitelist notifications disabled; request saved to CSV only.")
        else:
            view = WhitelistApprovalView(self, request_id, self._request_embed(row, user))
            try:
                await channel.send(view=view)
            except discord.HTTPException as e:
                print(f"[Whitelist] Failed to send approval message: {e}")

        await interaction.response.send_message(
            "\u2705 Your whitelist request has been submitted for review.",
            ephemeral=True,
        )
        print(f"[Whitelist] Request from {user} (SteamID {steam_id}) saved.")

    # ---- approval actions ----------------------------------------------------

    async def approve_request(self, interaction: discord.Interaction, request_id: str) -> None:
        if not self._is_admin(interaction):
            await interaction.response.send_message(
                "\u274c You don't have permission to approve requests.", ephemeral=True)
            return
        request = self._lookup_request(request_id)
        if request is None:
            await interaction.response.send_message(
                "\u274c Request not found (it may have been removed).", ephemeral=True)
            return
        if (request.get("isWhitelisted", "false") or "false").strip().lower() == "true":
            await interaction.response.send_message(
                "\u26a0\ufe0f This request was already approved.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        username = request.get("Username", "")
        err, code = await self._add_whitelist_user_rcon(
            username, request.get("Password", ""), request.get("SteamID", ""))
        if err:
            await interaction.followup.send(embed=discord.Embed(
                title="\u274c Approval Failed",
                description=f"Could not whitelist **{username}**:\n\n{err}",
                colour=discord.Colour.red(),
            ), ephemeral=True)
            return

        self._update_csv_row(request_id, {
            "Code": code,
            "isWhitelisted": "true",
            "Whitelisted By": str(interaction.user),
        })
        request = self._lookup_request(request_id)
        await self._finalize_approval(interaction.message, request, interaction.user, "approved")

        link_note = await self._link_requester(request.get("discord_id", ""), username)
        role_note = await self._set_role(interaction.guild, request.get("discord_id", ""), True,
                                         f"{username} approved by {interaction.user}")
        if role_note:
            link_note += "\n" + role_note

        submitter = await self._fetch_submitter(request.get("discord_id", ""))
        if submitter is not None:
            await self._send_approval_dm(submitter, username, request.get("SteamID", ""))

        await interaction.followup.send(
            f"\u2705 Approved **{username}** and added to the whitelist.\n{link_note}", ephemeral=True)
        print(f"[Whitelist] Approved {username} (SteamID {request.get('SteamID', '')})")

    async def _set_role(self, guild, discord_id, give: bool, why: str) -> str:
        """Give or take the whitelist role; returns a line for the admin ("" when off)."""
        _result, line = await roles.set_member_role(guild, discord_id, self._role_id, give, f"Whitelist: {why}")
        return line

    async def _after_removal(self, guild, username: str, discord_id: str, why: str) -> str:
        """After `removeuser`: confirm the account is gone from the server
        database, unlink it and take the whitelist role. Lines for the admin."""
        notes = [await self._confirm_removed(username)]
        rank_cog = self.bot.get_cog("RankSync")
        unlinked = []
        if rank_cog is not None:
            discord_id = discord_id or str((rank_cog.links_to(username) or [""])[0])
            unlinked = await rank_cog.unlink_account(username)
        if unlinked:
            notes.append("\u26d3\ufe0f Unlinked " + ", ".join(f"<@{d}>" for d in unlinked)
                         + f" from **{username}**.")
        else:
            notes.append(f"\u26d3\ufe0f No Discord account was linked to **{username}**.")
        notes.append(await self._set_role(guild, discord_id, False, why))
        return "\n".join(n for n in notes if n)

    async def _confirm_removed(self, username: str) -> str:
        """Check the account row left the server database (read again once if
        it still shows: the file can trail the server by a moment)."""
        for attempt in range(2):
            account, err = await self._server_account(username)
            if err:
                return f"\u26a0\ufe0f Couldn't check the server database: {err}"
            if account is None:
                return f"\u2705 **{username}** is gone from the server's account database."
            if attempt == 0:
                await asyncio.sleep(3)
        return (f"\u26a0\ufe0f **{username}** still shows in the server's account database after "
                "`removeuser`. Check with **Check Status** in a minute; if it is still there, "
                "run `/whitelistremove` again.")

    async def _link_requester(self, discord_id: str, username: str) -> str:
        """Link the requester to their approved username; returns a line for the admin."""
        rank_cog = self.bot.get_cog("RankSync")
        if rank_cog is None or not str(discord_id).isdigit():
            return "\u26a0\ufe0f Not linked: no requester Discord ID or rank sync not loaded."
        try:
            result, current = await rank_cog.link_account(int(discord_id), username)
        except Exception as e:
            print(f"[Whitelist] Auto-link failed for {username}: {e}")
            return "\u26a0\ufe0f Not linked (error). Use `/linkname` to link them."
        if result == "ok":
            return f"\U0001f517 Linked <@{discord_id}> to **{username}**."
        if result == "same":
            return f"\U0001f517 <@{discord_id}> was already linked to **{username}**."
        if result == "has_link":
            return (f"\u26a0\ufe0f Not linked: <@{discord_id}> is already linked to **{current}**. "
                    "Use `/linkname` to change it.")
        if result == "taken":
            return (f"\u26a0\ufe0f Not linked: **{username}** is already linked to another "
                    "Discord account (see `/listlinks`).")
        return "\u26a0\ufe0f Not linked: no username."

    async def deny_request(self, interaction: discord.Interaction, request_id: str) -> None:
        if not self._is_admin(interaction):
            await interaction.response.send_message(
                "\u274c You don't have permission to deny requests.", ephemeral=True)
            return
        await interaction.response.send_modal(
            DenyReasonModal(self, request_id, interaction.message))

    async def complete_denial(self, interaction: discord.Interaction,
                              request_id: str, message, reason: str) -> None:
        request = self._lookup_request(request_id)
        if request is None:
            await interaction.response.send_message(
                "\u274c Request not found (it may have been removed).", ephemeral=True)
            return
        self._update_csv_row(request_id, {
            "isWhitelisted": "false",
            "Notes": reason,
        })
        request = self._lookup_request(request_id)
        await self._finalize_approval(message, request, interaction.user, "denied", reason)

        submitter = await self._fetch_submitter(request.get("discord_id", ""))
        if submitter is not None:
            await self._send_denial_dm(submitter, reason)

        await interaction.response.send_message(
            "\u274c Denied. Reason recorded in the CSV.", ephemeral=True)
        print(f"[Whitelist] Denied request {request_id}: {reason}")

    async def delete_request(self, interaction: discord.Interaction, request_id: str) -> None:
        if not self._is_admin(interaction):
            await interaction.response.send_message(
                "\u274c You don't have permission to delete accounts.", ephemeral=True)
            return
        await interaction.response.send_modal(
            DeleteReasonModal(self, request_id, interaction.message))

    async def complete_deletion(self, interaction: discord.Interaction,
                                request_id: str, message, reason: str) -> None:
        request = self._lookup_request(request_id)
        if request is None:
            await interaction.response.send_message(
                "\u274c Request not found (it may have been removed).", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        username = request.get("Username", "")
        err, _code = await self._remove_whitelist_user_rcon(
            username, request.get("SteamID", ""))
        if err:
            await interaction.followup.send(embed=discord.Embed(
                title="\u274c Deletion Failed",
                description=f"Could not delete **{username}**:\n\n{err}",
                colour=discord.Colour.red(),
            ), ephemeral=True)
            return
        self._update_csv_row(request_id, {
            "isWhitelisted": "false",
            "Notes": reason,
        })
        request = self._lookup_request(request_id)
        await self._finalize_approval(message, request, interaction.user, "deleted", reason)
        notes = await self._after_removal(interaction.guild, username, request.get("discord_id", ""),
                                          f"{username} deleted by {interaction.user}: {reason}")
        await interaction.followup.send(
            f"\U0001f5d1\ufe0f Deleted **{username}**. Reason recorded in the CSV.\n{notes}",
            ephemeral=True)
        print(f"[Whitelist] Deleted account {username} (request {request_id}): {reason}")

    async def remove_approved_accounts(self, rows: list) -> tuple[list, list]:
        """Remove the server account of every approved request in `rows` (staff
        kept, see accounts_to_remove). Server only: the CSV, links and roles are
        the caller's. -> (usernames removed, lines for the admin)."""
        server_rows = await self._read_server_whitelist() or None  # [] = couldn't read
        remove, staff = accounts_to_remove(rows, server_rows)
        notes = []
        if staff:
            notes.append("Server accounts kept (staff): " + ", ".join(f"**{n}**" for n in staff))
        if not remove:
            notes.append("Server accounts: no approved account to remove.")
            return [], notes
        removed, failed = [], []
        for name, steam in remove:
            err, _cmd = await self._remove_whitelist_user_rcon(name, steam)
            if err and not removed and "offline" in err:
                notes.append(f"\u26a0\ufe0f Server accounts: none removed, {err}. Accounts still on "
                             "the server: " + ", ".join(n for n, _ in remove))
                return [], notes
            if err:
                failed.append(f"{name} ({err})")
            else:
                removed.append(name)
        print(f"[Whitelist] Removed {len(removed)} approved account(s): {removed}; failed: {failed}")
        notes.append(f"Server accounts removed: **{len(removed)}**.")
        if failed:
            notes.append("\u26a0\ufe0f Not removed: " + "; ".join(failed))
        return removed, notes

    def mark_deleted(self, usernames: list, note: str) -> int:
        """Mark the approved requests of `usernames` (any case) as deleted, as
        Delete Account does, so their requesters can apply again. -> rows changed."""
        names = {(u or "").strip().lower() for u in usernames}
        rows = self._read_csv()
        count = 0
        for row in rows:
            if _is_whitelisted(row) and (row.get("Username", "") or "").strip().lower() in names:
                row["isWhitelisted"] = "false"
                row["Notes"] = note
                count += 1
        if count:
            self._write_csv(rows)
        return count

    # ---- approved card: rename / password / status --------------------------

    def _approved_request(self, request_id: str) -> tuple[dict | None, str]:
        request = self._lookup_request(request_id)
        if request is None:
            return None, "\u274c Request not found (it may have been removed)."
        if (request.get("isWhitelisted", "") or "").strip().lower() != "true":
            return None, "\u274c This account isn't whitelisted any more."
        return request, ""

    def _is_in_game(self, username: str) -> bool:
        names = getattr(self.bot.state, "player_names", set()) or set()
        return username.lower() in {n.lower() for n in names}

    async def open_rename(self, interaction: discord.Interaction, request_id: str) -> None:
        if not self._is_admin(interaction):
            await interaction.response.send_message(
                "\u274c You don't have permission to manage the whitelist.", ephemeral=True)
            return
        request, err = self._approved_request(request_id)
        if err:
            await interaction.response.send_message(err, ephemeral=True)
            return
        await interaction.response.send_modal(RenameModal(
            self, request_id, interaction.message,
            request.get("Username", ""), request.get("Password", "")))

    async def open_password(self, interaction: discord.Interaction, request_id: str) -> None:
        if not self._is_admin(interaction):
            await interaction.response.send_message(
                "\u274c You don't have permission to manage the whitelist.", ephemeral=True)
            return
        _request, err = self._approved_request(request_id)
        if err:
            await interaction.response.send_message(err, ephemeral=True)
            return
        await interaction.response.send_modal(PasswordModal(self, request_id, interaction.message))

    async def complete_rename(self, interaction: discord.Interaction, request_id: str,
                              message, new_username: str, password: str) -> None:
        request, err = self._approved_request(request_id)
        if err:
            await interaction.response.send_message(err, ephemeral=True)
            return
        old = request.get("Username", "")
        new_username = new_username.replace('"', "").strip()
        if not new_username or not password:
            await interaction.response.send_message("\u274c Username and password are required.", ephemeral=True)
            return
        if new_username == old:
            await interaction.response.send_message("\u2139\ufe0f That's already the username.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        if self._is_in_game(old):
            await interaction.followup.send(
                f"\u274c **{old}** is in game. Ask them to log out first.", ephemeral=True)
            return
        if new_username.lower() != old.lower():
            taken, db_err = await self._server_account(new_username)
            if taken is not None:
                await interaction.followup.send(
                    f"\u274c An account named **{taken.get('username')}** already exists on the server.",
                    ephemeral=True)
                return
            if db_err:
                print(f"[Whitelist] Rename {old} -> {new_username}: {db_err}; relying on adduser")
        err, _code = await self._modify_whitelist_user_rcon(
            old, request.get("SteamID", ""), new_username=new_username,
            new_password=password, old_password=request.get("Password", ""))
        if err:
            await interaction.followup.send(embed=discord.Embed(
                title="\u274c Rename Failed",
                description=f"Could not rename **{old}**:\n\n{err}",
                colour=discord.Colour.red(),
            ), ephemeral=True)
            return
        self._update_csv_row(request_id, {"Username": new_username, "Password": password})
        request = self._lookup_request(request_id)
        await self._refresh_card(message, request)
        link_note = ""
        rank_cog = self.bot.get_cog("RankSync")
        if rank_cog is not None and hasattr(rank_cog, "rename_link"):
            if await rank_cog.rename_link(old, new_username):
                link_note = "\n\U0001f517 Discord link moved to the new username."
        await self._dm_credentials(request, "username", new_username, password)
        await interaction.followup.send(
            f"\u270f\ufe0f Renamed **{old}** \u2192 **{new_username}**. "
            f"The old character stays with the old name.{link_note}", ephemeral=True)
        print(f"[Whitelist] Renamed {old} -> {new_username} by {interaction.user}")

    async def complete_password(self, interaction: discord.Interaction, request_id: str,
                                message, new_password: str) -> None:
        request, err = self._approved_request(request_id)
        if err:
            await interaction.response.send_message(err, ephemeral=True)
            return
        if not new_password:
            await interaction.response.send_message("\u274c Password is required.", ephemeral=True)
            return
        username = request.get("Username", "")
        await interaction.response.defer(ephemeral=True)
        if self._is_in_game(username):
            await interaction.followup.send(
                f"\u274c **{username}** is in game. Ask them to log out first.", ephemeral=True)
            return
        err, _code = await self._modify_whitelist_user_rcon(
            username, request.get("SteamID", ""), new_password=new_password,
            old_password=request.get("Password", ""))
        if err:
            await interaction.followup.send(embed=discord.Embed(
                title="\u274c Password Change Failed",
                description=f"Could not change the password of **{username}**:\n\n{err}",
                colour=discord.Colour.red(),
            ), ephemeral=True)
            return
        self._update_csv_row(request_id, {"Password": new_password})
        request = self._lookup_request(request_id)
        await self._refresh_card(message, request)
        await self._dm_credentials(request, "password", username, new_password)
        await interaction.followup.send(f"\U0001f511 Changed the password of **{username}**.", ephemeral=True)
        print(f"[Whitelist] Password changed for {username} by {interaction.user}")

    async def show_status(self, interaction: discord.Interaction, request_id: str) -> None:
        if not self._is_admin(interaction):
            await interaction.response.send_message(
                "\u274c You don't have permission to manage the whitelist.", ephemeral=True)
            return
        request = self._lookup_request(request_id)
        if request is None:
            await interaction.response.send_message(
                "\u274c Request not found (it may have been removed).", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        username = request.get("Username", "")
        account, db_err = await self._server_account(username)
        server_online = self.bot.state.recent_rcon_probe(60) \
            if hasattr(self.bot.state, "recent_rcon_probe") else None
        linked_name = holder = None
        rank_cog = self.bot.get_cog("RankSync")
        if rank_cog is not None:
            did = request.get("discord_id", "")
            linked_name = rank_cog.pz_username_for_discord_id(did) if did else None
            holder = rank_cog.discord_id_for_pz_username(username)
        embed = discord.Embed(title=f"\U0001f50e Account status — {username}",
                              colour=discord.Colour.blurple(),
                              timestamp=datetime.datetime.now(datetime.timezone.utc))
        for name, value in account_status_fields(request, account, server_online,
                                                 getattr(self.bot.state, "player_names", ()),
                                                 linked_name, holder):
            embed.add_field(name=name, value=value[:1024], inline=False)
        if db_err:
            embed.set_footer(text=f"Server whitelist unknown: {db_err}"[:2048])
        await interaction.followup.send(embed=embed, ephemeral=True)

    async def _refresh_card(self, message, request: dict) -> None:
        """Redraw an approved card from the CSV row (new Username / Password / SteamID)."""
        if message is None:
            return
        submitter = await self._fetch_submitter(request.get("discord_id", ""))
        embed = self._request_embed(request, submitter)
        embed.add_field(name="Status", value=f"\u2705 Approved by {request.get('Whitelisted By') or '?'}",
                        inline=False)
        await cards.edit_card(message, WhitelistManageView(self, request.get("request_id", ""), embed),
                              "Whitelist")

    async def _dm_credentials(self, request: dict, changed: str, username: str, password: str) -> None:
        submitter = await self._fetch_submitter(request.get("discord_id", ""))
        if submitter is None:
            return
        note = ("Your **username** was changed. Your old character stays with the old name, "
                "so you'll start a new one." if changed == "username"
                else "Your **password** was changed.")
        await self._dm_submitter(submitter, discord.Embed(
            title="\U0001f511 PZ Tambayan login updated",
            description=f"{note}\n\n- **Username:** `{username}`\n- **Password:** `{password}`",
            colour=discord.Colour.blurple(),
        ))

    # ---- commands ------------------------------------------------------------

    @app_commands.command(
        name="whitelistsetup",
        description="Post the whitelist request button into the whitelist channel.",
    )
    async def cmd_whitelist_setup(self, interaction: discord.Interaction) -> None:
        role = discord.utils.get(interaction.guild.roles, name=self.bot.config.DEFAULT_ROLE)
        if role is None or role not in interaction.user.roles:
            await interaction.response.send_message(embed=discord.Embed(
                title="Permission Denied",
                description=f"You need the **{self.bot.config.DEFAULT_ROLE}** role.",
                colour=discord.Colour.red(),
            ), ephemeral=True)
            return

        channel = self._channel()
        if channel is None:
            await interaction.response.send_message(
                "Whitelist channel is not configured (WHITELIST_CHANNEL_ID).",
                ephemeral=True,
            )
            return

        await channel.send(view=self.view)
        await interaction.response.send_message(
            "Whitelist button posted.",
            ephemeral=True,
        )

    @app_commands.command(
        name="whitelist",
        description="Open the whitelist request form.",
    )
    async def cmd_whitelist(self, interaction: discord.Interaction) -> None:
        refusal = self.refusal_for(interaction.user)
        if refusal:
            await interaction.response.send_message(refusal, ephemeral=True)
            return
        await interaction.response.send_modal(WhitelistModal(self))

    @app_commands.command(
        name="whitelistcancel",
        description="Cancel a member's pending whitelist request(s) so they can apply again.",
    )
    @app_commands.describe(member="The Discord member", reason="Why (optional)")
    async def cmd_whitelist_cancel(self, interaction: discord.Interaction,
                                   member: discord.Member, reason: str = None) -> None:
        if not self._is_admin(interaction):
            await interaction.response.send_message(
                "❌ You don't have permission to manage the whitelist.", ephemeral=True)
            return
        count = self.cancel_pending(member, str(interaction.user), reason)
        if count:
            await interaction.response.send_message(
                f"\U0001f5d1️ Cancelled {count} pending request(s) from {member.mention}. "
                "They can apply again.", ephemeral=True)
        else:
            await interaction.response.send_message(
                f"{member.mention} has no pending whitelist request.", ephemeral=True)

    def cancel_pending(self, member, by: str, reason: str | None = None) -> int:
        """Mark every pending request of this member as cancelled (a Notes entry). -> how many."""
        # Rows are changed in place and written back once: old rows (from before
        # request ids were stored) have no `request_id` to update them by.
        note = f"Cancelled by {by}" + (f": {reason.strip()}" if reason and reason.strip() else "")
        rows = self._read_csv()
        count = 0
        for row in rows:
            if is_pending(row) and request_belongs_to(row, getattr(member, "id", ""), str(member)):
                row["Notes"] = note
                count += 1
        if count:
            self._write_csv(rows)
            print(f"[Whitelist] {by} cancelled {count} pending request(s) from {member}.")
        return count

    # ---- manual whitelist management ----------------------------------------

    @app_commands.command(
        name="whitelistadd",
        description="Manually add a user to the whitelist (username + password + SteamID).",
    )
    @app_commands.describe(
        username="In-game username",
        password="Account password",
        steamid="17-digit SteamID64",
        member="Discord member to give the whitelist role (optional)",
    )
    async def cmd_whitelist_add(self, interaction: discord.Interaction,
                                username: str, password: str, steamid: str,
                                member: discord.Member = None) -> None:
        if not self._is_admin(interaction):
            await interaction.response.send_message(
                "\u274c You don't have permission to manage the whitelist.", ephemeral=True)
            return
        error = _validate_steam_id(steamid)
        if error:
            await interaction.response.send_message(f"\u274c {error}", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        err, _code = await self._add_whitelist_user_rcon(username, password, steamid)
        if err:
            await interaction.followup.send(embed=discord.Embed(
                title="\u274c Add Failed",
                description=f"Could not whitelist **{username}**:\n\n{err}",
                colour=discord.Colour.red(),
            ), ephemeral=True)
            return
        role_note = ""
        if member is not None:
            role_note = await self._set_role(interaction.guild, member.id, True,
                                             f"{username} added by {interaction.user}")
        await interaction.followup.send(
            f"\u2705 Added **{username}** (SteamID `{steamid}`) to the whitelist."
            + (f"\n{role_note}" if role_note else ""), ephemeral=True)
        print(f"[Whitelist] Manually added {username} (SteamID {steamid}) by {interaction.user}")

    @app_commands.command(
        name="whitelistmodify",
        description="Modify a whitelisted user (password / username / SteamID).",
    )
    @app_commands.describe(
        username="Current username",
        steamid="Current SteamID",
        new_username="New username (leave empty to keep)",
        new_password="New password (leave empty to keep)",
        new_steamid="New SteamID (leave empty to keep)",
    )
    async def cmd_whitelist_modify(self, interaction: discord.Interaction,
                                   username: str, steamid: str,
                                   new_username: str = None,
                                   new_password: str = None,
                                   new_steamid: str = None) -> None:
        if not self._is_admin(interaction):
            await interaction.response.send_message(
                "\u274c You don't have permission to manage the whitelist.", ephemeral=True)
            return
        if not (new_username or new_password or new_steamid):
            await interaction.response.send_message(
                "\u274c Provide at least one field to modify "
                "(`new_username`, `new_password`, or `new_steamid`).", ephemeral=True)
            return
        if new_steamid:
            error = _validate_steam_id(new_steamid)
            if error:
                await interaction.response.send_message(f"\u274c {error}", ephemeral=True)
                return
        await interaction.response.defer(ephemeral=True)
        err, _code = await self._modify_whitelist_user_rcon(
            username, steamid, new_username or "", new_password or "", new_steamid or "")
        if err:
            await interaction.followup.send(embed=discord.Embed(
                title="\u274c Modify Failed",
                description=f"Could not modify **{username}**:\n\n{err}",
                colour=discord.Colour.red(),
            ), ephemeral=True)
            return
        changed = []
        if new_username:
            changed.append(f"username \u2192 `{new_username}`")
        if new_password:
            changed.append("password")
        if new_steamid:
            changed.append(f"SteamID \u2192 `{new_steamid}`")
        await interaction.followup.send(
            f"\u2705 Modified **{username}** ({', '.join(changed)}).", ephemeral=True)
        print(f"[Whitelist] Modified {username} by {interaction.user}: {', '.join(changed)}")

    @app_commands.command(
        name="whitelistlist",
        description="List all whitelisted users.",
    )
    async def cmd_whitelist_list(self, interaction: discord.Interaction) -> None:
        if not self._is_admin(interaction):
            await interaction.response.send_message(
                "\u274c You don't have permission to view the whitelist.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        users = await self._read_server_whitelist()
        if not users:
            await interaction.followup.send("No whitelisted users found.", ephemeral=True)
            return
        users = sorted(users, key=lambda u: u["username"].lower())
        lines = []
        for u in users:
            role = "Admin" if u.get("role", 2) >= 7 else "Player"
            sid = u.get("steamid", "") or "\u2014"
            lines.append(f"**{u['username']}** \u00b7 SteamID `{sid}` \u00b7 {role}")
        embeds = []
        for i in range(0, len(lines), 20):
            embeds.append(discord.Embed(
                title=f"\U0001f4dd Whitelisted Users ({len(users)})",
                description="\n".join(lines[i:i + 20]),
                colour=discord.Colour.blue(),
            ))
        await interaction.followup.send(embeds=embeds, ephemeral=True)

    @app_commands.command(
        name="whitelistremove",
        description="Remove a user from the whitelist by username.",
    )
    @app_commands.describe(
        username="Username to remove",
        reason="Reason for removal (optional)",
    )
    async def cmd_whitelist_remove(self, interaction: discord.Interaction,
                                   username: str, reason: str = None) -> None:
        if not self._is_admin(interaction):
            await interaction.response.send_message(
                "\u274c You don't have permission to manage the whitelist.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        user = await self._lookup_user(username)
        if user is None:
            await interaction.followup.send(
                f"\u274c User **{username}** was not found in the whitelist.", ephemeral=True)
            return
        steamid = user.get("steamid", "")
        err, _code = await self._remove_whitelist_user_rcon(username, steamid)
        if err:
            await interaction.followup.send(embed=discord.Embed(
                title="\u274c Remove Failed",
                description=f"Could not remove **{username}**:\n\n{err}",
                colour=discord.Colour.red(),
            ), ephemeral=True)
            return
        msg = f"\U0001f5d1\ufe0f Removed **{username}** from the whitelist."
        if reason:
            msg += f"\nReason: {reason}"
        msg += "\n" + await self._after_removal(interaction.guild, username,
                                               requester_for_username(self._read_csv(), username),
                                               f"{username} removed by {interaction.user}")
        await interaction.followup.send(msg, ephemeral=True)
        print(f"[Whitelist] Removed {username} (SteamID {steamid or '-'}) "
              f"by {interaction.user}; reason: {reason or '-'}")

    @app_commands.command(
        name="whitelistclear",
        description="Remove the server account of every approved whitelist request.",
    )
    @app_commands.describe(confirm=f"Type {CLEAR_CONFIRM} to confirm", reason="Reason (optional)")
    async def cmd_whitelist_clear(self, interaction: discord.Interaction, confirm: str,
                                  reason: str = None) -> None:
        if not self._is_admin(interaction):
            await interaction.response.send_message(
                "\u274c You don't have permission to manage the whitelist.", ephemeral=True)
            return
        if " ".join((confirm or "").split()).upper() != CLEAR_CONFIRM:
            await interaction.response.send_message(
                f"Nothing changed. To clear the whitelist, type `{CLEAR_CONFIRM}` in `confirm`.",
                ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        by = str(interaction.user)
        note = f"Whitelist cleared by {by}" + (f": {reason.strip()}" if reason and reason.strip() else "")
        async with self._submit_lock:  # no request is saved while the CSV is rewritten
            rows = self._read_csv()
            removed, notes = await self.remove_approved_accounts(rows)
            marked = self.mark_deleted(removed, note)
        rank_cog = self.bot.get_cog("RankSync")
        unlinked = roles_taken = 0
        for name in removed:
            if rank_cog is not None:
                unlinked += len(await rank_cog.unlink_account(name))
            did = requester_for_username(rows, name)
            if did:
                result, _line = await roles.set_member_role(interaction.guild, did, self._role_id, False,
                                                            f"Whitelist: {note}")
                roles_taken += result == roles.TAKEN
        if removed:
            notes.append(f"Requests marked deleted: **{marked}** (they can apply again). "
                         f"Unlinked: **{unlinked}**. Whitelist role taken: **{roles_taken}**.")
        await interaction.followup.send(embed=discord.Embed(
            title="\U0001f5d1\ufe0f Whitelist Cleared" if removed else "\U0001f5d1\ufe0f Whitelist Clear",
            description="\n".join(notes), colour=discord.Colour.red()), ephemeral=True)
        print(f"[Whitelist] /whitelistclear by {by}: removed {len(removed)}, marked {marked}, "
              f"unlinked {unlinked}, roles {roles_taken}")

    @app_commands.command(
        name="whitelistrolesync",
        description="Give the whitelist role to everyone with an approved request.",
    )
    async def cmd_whitelist_role_sync(self, interaction: discord.Interaction) -> None:
        if not self._is_admin(interaction):
            await interaction.response.send_message(
                "\u274c You don't have permission to manage the whitelist.", ephemeral=True)
            return
        if not self._role_id:
            await interaction.response.send_message(
                "\u274c No whitelist role set (`WHITELIST_ROLE_ID` in the bot config).", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        counts = {}
        for discord_id in whitelisted_requesters(self._read_csv()):
            result, line = await roles.set_member_role(interaction.guild, discord_id, self._role_id, True,
                                                       f"Whitelist role sync by {interaction.user}")
            if result in (roles.FORBIDDEN, roles.NO_ROLE):
                await interaction.followup.send(line, ephemeral=True)
                return
            counts[result] = counts.get(result, 0) + 1
        await interaction.followup.send(
            f"\U0001f3ad Whitelist role: given to **{counts.get(roles.GIVEN, 0)}**, "
            f"already had it **{counts.get(roles.ALREADY, 0)}**, "
            f"not in the server **{counts.get(roles.NO_MEMBER, 0)}**"
            + (f", failed **{counts[roles.FAILED]}**" if counts.get(roles.FAILED) else "") + ".",
            ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(WhitelistCog(bot))
    print("[Whitelist] Extension loaded.")
