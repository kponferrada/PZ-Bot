# PZ Tambayan Discord Bot

The Discord bot for the **PZ Tambayan** Project Zomboid (Build 42) dedicated server.
It is a refactor of [JeevesBot](https://github.com/StewBagger/Jeeves) (MIT © StewBagger).

This README is the project's only user and operator document. Maintainer notes
(architecture, invariants, known traps) are in [`CLAUDE.md`](CLAUDE.md). The
commented reference for every config key is [`bot/config.env.example`](bot/config.env.example).

## How it works

The bot does **not** run on the game server. It runs on a separate Linux VPS and
reaches the server two ways:

| Channel | Used for |
|---|---|
| **RCON** | `players`, `servermsg`, `save`, `quit`, `kickuser`, `adduser`, `teleport`, `setaccesslevel`, … |
| **SFTP** | the file bridge to the server mods (`Lua/`), log tailing (`Logs/`), the server `.ini`, the player DB (`db/pzserver.db`), the Workshop manifest |

The server mods only read and write small files in `Zomboid/Lua/`. They cannot
tell whether a file was written by a local process or over SFTP, so every
bridge feature works from a remote VPS.

The bot can **stop** the server (save → kick → quit over RCON). It cannot
**start** it. The host brings the process back up and applies Workshop updates
on boot.

## Features

| Feature | Module(s) | Needs (server side) | Toggle key |
|---|---|---|---|
| Join / leave / welcome banners, split-screen players | `player_tracker.py`, `player_banner.py` | `Logs/*_user.txt` | `join_leave` |
| Death certificates (portrait from the `/linkme` Discord avatar, injury diagram, cause, survival time, day/week counts) | `death_log.py`, `death_card.py`, `death_store.py` | Death Log mod (`2972685375`) | `deaths` |
| Auto-updating status dashboard (embed or rendered card) | `server_status.py`, `status_card.py`, `game_calendar.py` | BLib2 Admin (*Discord bot bridge*) or Jeeve's Integration | `status_dashboard` |
| Server up / restarting / down banners | `main.py` (`monitor_server_state`) | RCON | `server_up_down` |
| One-line "Server is down · restarting" / "Server is back up" notices in extra channels (`STATUS_NOTICE_CHANNEL_IDS`): one "down" per outage, at once for a restart the bot started, otherwise after 60 s offline (brief blips post nothing); "up" only after a "down". The time is a Discord timestamp | `main.py`, `status_notice.py` | RCON | `status_notices` |
| In-game ↔ Discord chat relay | `chat_relay.py` | BLib2 Admin or Jeeve's Integration | `chat_relay` |
| In-game name colours from the Barangay Tales reputation ladder (or Discord roles) | `rank_sync.py`, `bt_progression.py` | BLib2 Admin or Jeeve's Integration, Barangay Tales | — |
| Siege Night warnings, start, per-wave, who falls or leaves as it happens, end, each siege's results (with Barangay Tales 2 / Barangay Siege); admin control | `siege_night.py` | Siege Night (`3669589584`) + BLib Admin (BLib 0.8+, setting *Siege Night bot bridge*); the old `siege-night-bridge` mod still works for status, but never answers commands | `siege_night` |
| In-game admin from Discord: give items / XP / tokens (held for the next login when the player is offline), heal, unstuck, whisper, players with positions, and the game's own admin commands (god mode, invisible, no-clip, teleport, kick, ban, horde, weather, helicopter, vehicles, save, any other with `/gamecmd`) | `game_admin.py`, `lua_bridge.py` | BLib2 Admin (*Discord bot bridge*) for the first group, RCON for the rest | — |
| Airdrop / supply-event notices and triggers. A personal drop pings the player it landed near if they are linked (`/linkme`); supply drop events ping `EVENT_PING_ROLE_ID` | `jeeves_drops.py` | Jeeve's Drops | `airdrops` |
| Jamie's Fortune jackpot announcements | `jamies_fortune.py` | Jamie's Fortune | `jackpots` |
| Jamie's Collapse announcements as cards: event start, results, reminders, event nights, votes, season champions, live moments, leaderboards and the Blood Run. Each has a subtitle, stat blocks (players still in, next collapse as a live countdown, zone status), medal kill boards and the MVP on results; vote options show as coloured buttons (vote in game). Players named in a post who are linked (`/linkme`) are pinged in place of their name (not on leaderboards or the "Season so far" line) | `jamies_collapse.py` | Jamie's Collapse (`3821310744`; its admin panel's Discord switch on) | `collapse`; pings: `collapse_mentions` |
| Workshop update checker → controlled restart | `mod_checker.py`, `restart_watch.py` | Steam Web API (key for unlisted items) | `mod_updates` |
| Scheduled restarts (UTC hours) | `restart_watch.py` | RCON | `scheduled_restarts` |
| Restart notices (countdown, kick warning, deferral) | `restart_watch.py` | RCON | `restarts` |
| Whitelist applications, approval (also links the requester's Discord account to the approved username, like `/linkme`), admin. An approved card has Change Username, Change Password, Check Status and Delete Account buttons | `whitelist.py`, `rank_sync.py` | RCON, SFTP (`db/pzserver.db` for the status) | `whitelist` |
| Leaderboards as pictures with menus: `/leaderboard` (every leader, or one board for players or factions), `/stats` (a player's record), [more below](#leaderboards) | `stats.py`, `lb_views.py`, `lb_draw.py`, `lb_boards.py`, `lb_periods.py` | BLib2 with *Leaderboards by date* and *Leaderboard files for the bot* on, Barangay Tales 2 | — |
| Survivor cards: `/whoami`, `/scoreboard` and the drawn record in `/stats`, with the character in 3D, [more below](#survivor-cards) | `survivors.py`, `survivor_records.py`, `survivor_files.py`, `survivor_draw.py`, `scripts/survivor_worker.py`, `scripts/survivor_cards/` | the leaderboards; the character needs BLib2's character files | `survivor_cards` |
| `/economy`: the fullest wallets | the same | BLib2 Economy's `economy.json` | `economy_card` |
| Memorial card at a death; off, or when it cannot be drawn, the death certificate | `survivors.py`, `death_log.py` | as the death certificates | `memorial_cards` |
| Milestone posts: kill titles from 1,000 zombies, 28 / 100 / 196 / 365 days alive | `survivors.py` | the leaderboards, Barangay Tales 2 | `milestone_cards` |
| `/studio`: the survivor studio inside Discord, [more below](#survivor-studio) | `survivor_web.py`, `scripts/studio_page/` | nothing on the game server; an HTTPS address and the art folders | `survivor_studio` |
| The bot's copy of the leaderboards (`leaderboards.db`), a notice to staff when copying stops, `/leaderboardsync` | `lb_sync.py`, `lb_files.py`, `lb_store.py` | the same | — |
| One "All boards" message that updates itself (`LEADERBOARD_CHANNEL_ID`) | `stats.py` | the same | `leaderboard_message` |
| The winners of each closed week (`WEEKLY_WINNERS_CHANNEL_ID`) | `stats.py` | the same | `weekly_winners` |
| `/rpleaderboard`: weekly RP standings (players and factions), fire ranks and the title each top-5 place earns | `weekly_rp.py`, `bt_progression.py` | Barangay Tales v2 (`BLib2/mods/barangaytales2/progression.json`) | — |
| `/repboard`: top 5 survivors / factions drawn on the Reputation Ranking poster | `weekly_rp.py`, `rep_board.py`, `bt_progression.py` | Barangay Tales (same export) | — |
| `/modlist`: every Workshop item as "Mod Name - <Workshop page>" in the server's order (names from the Workshop, or the item's mod.info when unlisted), a summary of Mods=/Map=, and the list as a text file (paste it into the workspace Mod Builder to make a Steam collection) | `jeeves_modmanager.py`, `server_config.py`, `mod_checker.py` | server `.ini`, Steam Workshop | — |
| Feature toggles | `features.py`, `feature_controls.py` | — | — |
| Cleanup of regenerable bot files | `cleanup.py` | — | — |

Toggle keys are switched at runtime with `/enable` and `/disable` and listed by
`/features`. The state survives restarts in `feature_state.json`
(override with `FEATURE_STATE_PATH`).

## Commands

Admin commands require the Discord role named by `DEFAULT_ROLE` (default `Admin`).
`/help` (admin) prints the same list in Discord.

**Everyone:** `/myrank`, `/onlineplayers`, `/linkme`, `/stats [player] [period]`, `/whoami [player]`, `/scoreboard`, `/economy`, `/studio`,
`/leaderboard [board] [period] [show] [npc_group] [dates]`, `/rpleaderboard [board] [limit]`, `/repboard [board] [period]`, `/features`, `/whitelist`.

**Admin:**

| Area | Commands |
|---|---|
| Status | `/hello`, `/online`, `/players`, `/playerlist`, `/modlist`, `/help` |
| Server control | `/msg`, `/announce`, `/playsound`, `/teleport`, `/setaccesslevel`, `/kickall [reason]` (notice now, kick everyone 1 min later; `cancel: True` stops it), `/stop` |
| Restarts | `/restart` (countdown), `/restartnow` (kick in 30 s), `/deferrestart <minutes>` (max 720, auto-resumes), `/cancelrestart [restore]`, `/restartstatus`, `/forcemodupdate`, `/maintenance [reason] [minutes] [end]` (countdown and kick, no restart) |
| Ranks and links | `/setrank`, `/syncranks`, `/linkname`, `/unlinkname`, `/unlinkall`, `/listlinks` |
| In game (BLib2 Admin) | `/giveitem <player> <item> [count] [offline]`, `/give <item> [count] [faction]`, `/givekit <kit> [faction]`, `/kits`, `/finditem <query>`, `/givexp`, `/givetokens`, `/pending`, `/heal`, `/unstuck`, `/whisper`, `/gameplayers`, `/whereis` |
| In game (RCON) | `/tpto <player> <x> <y> [z]`, `/godmode`, `/invisible`, `/noclip`, `/kick`, `/ban`, `/unban`, `/horde <count> [player]`, `/weather`, `/chopper`, `/addvehicle`, `/save`, `/gamecmd <command>` (any in-game admin command as typed in game; `quit` refused) |
| Siege Night | `/siegestatus`, `/siegestart`, `/siegestop`, `/siegeschedule <day>` |
| Drops | `/airdrop [player] [crate]`, `/airdropstatus`, `/supplyevent`, `/supplyeventstatus` |
| Whitelist | `/whitelistsetup`, `/whitelistadd`, `/whitelistmodify`, `/whitelistlist`, `/whitelistremove`, `/whitelistclear`, `/whitelistcancel`, `/whitelistrolesync` |
| Features | `/enable <feature>`, `/disable <feature>` |
| Seasons | `/seasonreset <season> confirm:RESET SEASON`, `/seasoninfo` (see below) |
| Panels | `/adminpanel`, `/playerpanel` (see below) |

### Restart flow

All restarts (scheduled, mod update, `/restart`, `/forcemodupdate`, a deferral
that expires) use one sequence:

- **No players online:** save, post the banner, quit.
- **Players online:** a countdown of `MOD_CHECK_RESTART_DELAY_SECONDS` (default 300 s).
  Kick warning at T-120 s, `save` at T-90 s, `kickuser` everyone at T-60 s, then save and `quit` at T-0.

`/maintenance [reason] [minutes]` runs the same countdown (kick warning, save,
kick) but doesn't quit: at T-0 it kicks anyone left, saves, and leaves the
server up for an admin to restart from the console. With no players online it
kicks and saves at once. For `minutes` (default 60, max 720) it holds
scheduled and mod-update restarts and `/kickall`, and the up/down monitor
treats the outage as planned: no "restarting" or "went offline" banners, then
"Maintenance complete" when the server is back. `/maintenance end: True`
cancels the countdown, or ends maintenance when the server wasn't restarted.
`/deferrestart` is refused while maintenance runs. Kicked players can rejoin
until the server goes down.

`/restartnow` saves at once, kicks after 30 s, then quits. A restart is refused
when one is already running or when RCON does not answer. Scheduled hours come
from `RESTART_SCHEDULE_UTC` (default `4,10,16,22`, UTC).

Stopping or moving a restart:

- `/deferrestart <minutes>` (duration required, max 720) stops the countdown of
  any restart, or the scheduled one about to start, and runs it when the time is
  up. With nothing pending it only pauses scheduled and mod-update restarts.
- `/cancelrestart` stops a scheduled or admin restart (`/restart`,
  `/restartnow`, `/forcemodupdate`), counting down or deferred. **A restart
  started by the mod-update check can't be cancelled, only deferred.** With no
  restart running it skips the next scheduled restart; `restore: True` brings
  it back. Once players are being kicked (T-60 s) nothing can stop it.
- A scheduled restart that falls within `SCHEDULED_SKIP_AFTER_UPDATE_MINUTES`
  (default 60, 0 = off) after a mod-update restart is skipped, with a notice;
  the next scheduled hour runs as normal.
- Siege nights: a countdown restart (scheduled, mod update, `/restart`,
  `/forcemodupdate`) doesn't start while a siege night is under way (the siege
  status file says `active` or an open night) or due within
  `SIEGE_RESTART_LEAD_MINUTES` (default 1, from the status dashboard's estimate
  of the siege's real start), with players on. A countdown already running
  pauses when a siege starts, until players are being kicked. Either way the
  restart waits for the siege to end, then runs, with notices in Discord and in
  game; at most `SIEGE_RESTART_MAX_WAIT_MINUTES` (default 180, 0 = never wait).
  A status file older than 2 minutes doesn't hold it. `/restartnow` never waits.
  The wait is a deferral: `/deferrestart` replaces it and `/cancelrestart`
  cancels it (a mod-update restart's can only be deferred).
- `/restartstatus` shows what is running, any deferral, the next two scheduled
  restarts (and whether they are skipped) and the last mod-update restart.

The last mod-update restart and a skipped scheduled slot are kept in
`restart_state.json` so a bot restart doesn't forget them.

### Admin panel

`/adminpanel` posts the control panel into `ADMIN_PANEL_CHANNEL_ID` (or the
channel it is run in): one card per group (Restarts, Server, Players & Ranks,
Whitelist, Events, In game: give & help, In game: moderate, In game: world, Bot), with the buttons inside the card. Running it again
replaces the bot's earlier panel cards in that channel.

Each button runs the admin slash command of the same name. A command with
parameters opens a form built from them (text boxes, dropdowns for choices and
yes/no, a member picker); submitting the form runs it. Stop server, Restart,
Restart now, Force mod update, Start/Stop siege and Supply event ask for
confirmation first. Only members with the admin role (`DEFAULT_ROLE`) can use
the buttons, and replies are private where the command's are. Put the panel in a
staff-only channel.

### Player panel and status card buttons

The player buttons are **My rank**, **Online players**, **Link account**, **My card**, **Player stats**,
**Barangay ID**, **Scoreboard**, **Economy**, **Survivor studio**,
**Leaderboards**, **RP leaderboard**, **Rep board** and **Apply for whitelist**.
Each one runs the player command of the same name (`/myrank`, `/onlineplayers`, `/linkme`,
`/stats`, `/whoami`, `/scoreboard`, `/economy`, `/studio`, `/leaderboard`, `/rpleaderboard`, `/repboard`, `/whitelist`). Commands
that take options open a form first. Anyone in the server can use them, and
every answer is private to the person who clicked, so nothing is posted into the
channel.

`/playerpanel` (admin) posts them all as their own card into
`PLAYER_PANEL_CHANNEL_ID` (or the channel it is run in); running it again
replaces the earlier one.

### Status card

In `STATUS_MODE=embed` the status message (`STATUS_CHANNEL_ID`, every 30 s) is
one card (a Discord Components V2 card), with everything below inside it:

1. the server name and **Server status** (title), then one status
   line: Online / Offline (amber "data delayed" when RCON is quiet but the
   bridge files are fresh), the server age (`Day 670`) and the next restart as
   Discord timestamps: each viewer sees it in their own timezone, and "in 6
   hours" counts down by itself. It follows the restart controls: a running
   countdown shows "Restarting in …", a deferral its new time, and a skipped
   scheduled slot is passed over;
2. after a gap, the values stacked (a V2 card has no columns), each a small
   grey label over its value: **Survivors** (`2 / 32 · peak today 16`; no
   names; the peak is the most online since midnight Philippine time),
   **In-game** (`May 10, 1995 · 2:52 AM · Night`) and **Weather**
   (`Clear · 10°C`); then, under a divider, **Next siege night**: the siege day and its in-game
   date, how many sieges have been survived (and the siege's status when it
   is coming tonight or running), and **when it starts in real life** (a
   Discord timestamp, e.g. "Oct 26, 1:15 PM · in 2 days").
   The real time is worked out from the siege's in-game start
   (`SiegeNight.SiegeStartHour` in the server's `*_SandboxVars.lua`, default
   20:00) and how fast the in-game clock is running, which the bot measures
   from the world status over the last 15 minutes. It appears about 2 minutes
   after the bot starts, hides during a siege, and assumes the clock keeps
   running (a server that pauses when empty starts the siege later).
   It is worked out once and then stays put. The game clock stops while the
   server is down and can pause while it is empty, so the siege moves later
   then; the time is worked out again after every server restart and when
   players go from 0 to 1, using the last clock speed measured (the day length
   doesn't change). It is also redone for a new siege day or start hour, and
   when its time passes with players on and no siege. Nothing is redone while
   the server is empty.

   The player count on the card comes from the mod's world status while that
   file is fresh. When the server empties the mod stops writing it, so the bot
   then asks the server over RCON (`players`) instead, and the count drops to 0
   straight away rather than staying on the last player until a restart;
3. a graph of players online over the
   last 24 hours (Philippine time; one point per 5 minutes, the highest count
   seen in it, joined by straight lines, with a dot on the peak; gaps where the
   bot was down). It is amber on a transparent background, so it reads on
   Discord's light and dark themes;
4. under a divider, four buttons: **My rank**, **Online players**, **Player
   stats**, **Leaderboards** (`/leaderboard`; private answers, as above).
   **Online players** (`/onlineplayers`) lists who is on, from the same data as
   the card. RP leaderboard, Rep board, Link account and Apply for whitelist
   are on `/playerpanel` only;
5. the footer line.

The bot records the player count itself from the status loop and keeps 24
hours of it in `player_history.json`, so the graph starts empty on a fresh
install and fills in over a day. An older status message (a classic embed
from v0.6.1-v0.6.5 or the v0.6.0 card) is turned into the new card on the
first update, or replaced by a new message if Discord refuses the edit.

`STATUS_MODE=image` posts the illustrated card instead: the art in
`assets/status-card-template.png` with the server name, ONLINE / OFFLINE (amber
dot when RCON is quiet but the bridge files are fresh), each value in its beige
box, the number of players online (no names), and the 24-hour graph on the
chalkboard, with the same four buttons under it. It is a JPEG (~0.4 MB) and is
only redrawn and re-posted when something on it changes. The in-game clock
moves every update while the server is up, so in practice that is most updates
while it is online and none while it is offline. The text on the card can't be
copied.

To change the art, keep the layout of the template (positions are in
`status_card.py`: `PILLS` and the `_*_BOX` areas whose baked placeholder text
is erased once at startup).

### Cards

The bot's other messages with buttons (whitelist panel, request and approval
cards, `/listlinks` pages, the admin and player panels) are Components V2
cards: the text and the buttons sit in one box. Cards posted before this keep working; the bot turns
an old request card into the new layout the next time it updates it. Re-run
`/whitelistsetup` to replace the old whitelist panel. Needs discord.py 2.7+.

### One account per Discord user, one request at a time

**Apply for Whitelist** and `/whitelist` refuse, privately and with the reason, when:

- **the Discord account is linked** to an in-game account (approving a request links the requester, as `/linkme` would). If that account was deleted, reset or renamed, an admin runs `/unlinkname`. Only admins can unlink: `/unlinkme` is admin-only;
- **a request of theirs is still pending**: never acted on by staff (not approved, denied, deleted or cancelled). Rows staff acted on never block, including a deleted account whose reason was left blank. If a pending request should no longer count (for example its approval card was deleted), an admin runs `/whitelistcancel <member>`.

A form opened before either became true is refused the same way and isn't saved. Admin commands (`/whitelistadd` and the rest) aren't limited.

### New season: archive and clear the bot's data

`/seasonreset season:<name of the new season> confirm:RESET SEASON` (admin; **New season** on the admin
panel's Bot card) starts the bot's data from scratch for a new season. It first copies everything the bot
saved during the season into `archive/<date>-<time>-<old season>/` in the bot folder (gitignored), then
empties it:

| Data | File | After the reset |
|---|---|---|
| Death log | `deaths.json` | Empty. The death card's registry number (`BT-DC-<date>-<n>`) and the today/this-week counts start at 1 again |
| Known players | `players.db` | Empty. Everyone's first join of the season gets the **new player** banner, not "returning" |
| Whitelist requests | `whitelist_requests.csv` | Empty (header kept). Old request cards' buttons answer "Request not found" |
| Discord-to-PZ links | `rank_links.json` | Empty, as `/unlinkall` (rank roles come off). Everyone can `/linkme` or apply again |

The archive folder also holds `season.json` (which season ended, when, who reset it, rows archived).
Anything other than `RESET SEASON` in `confirm` changes nothing.

It also takes back what the bot gave during the season:

| Given | After the reset |
|---|---|
| Server whitelist accounts of approved requests | Removed over RCON, as `/whitelistclear` does (see below). With the server offline none are removed: the reply lists them; remove them with `/whitelistremove` once the server is up (the new requests file is empty, so `/whitelistclear` won't find them) |
| Whitelist role (`WHITELIST_ROLE_ID`) | Taken from everyone who has it |
| Rank roles (`RANK_LADDER_ROLES`) | Taken from everyone who has one, linked or not |

So everyone applies for the whitelist again. Accounts added by hand on the server (not through a request)
stay.

The bot's own settings stay: feature toggles, restart and mod-update state, the 24-hour player graph.
Other data on the game server is not touched: characters (`players.db` in the save), the Barangay Tales
export. Wipe or reset those with the server. The leaderboards (`leaderboards.db`) keep every season: the reset only
agrees to the next new season on the server, so the bot goes over to it by itself. The death card's total number is
all-time and goes on. Survivor cards (`survivors.db`) stay too: studio designs, who shows their skills and wallet, and
resident numbers, which are counted anew for each season.

`season_state.json` keeps the current season and the list of archived ones (`/seasoninfo`). After a reset the
bot no longer seeds known players from the server (leaderboards, `db/<server>.db`), so last season's players are
not counted as returning; a player is known from their first join this season.

To restore a season, stop the bot and copy the files from its archive folder back into `bot/`.

### Clear the whitelist

`/whitelistclear confirm:CLEAR WHITELIST [reason]` (admin; **Clear all** on the admin panel's Whitelist card)
removes the server account of every approved request (`removeuser` + `removeSteamID` over RCON, as
**Delete Account**). Staff accounts (access level above player on the server) and accounts added on the
server without a request stay. For each account removed it marks the request deleted (the reason goes in
`Notes`), unlinks the Discord account and takes the whitelist role, so the player can apply again. With the
server offline nothing changes. Anything other than `CLEAR WHITELIST` in `confirm` changes nothing.
`/seasonreset` removes the same accounts as part of a new season.

### Season reset: unlink everyone

`/unlinkall confirm:UNLINK ALL` (admin; **Unlink all** on the admin panel) removes every Discord-to-PZ link at
once. It first copies the links to `rank_links-backup-<date>-<time>.json` in the bot folder (gitignored), then
undoes what the links gave, as `/unlinkname` does for one member: with `RANK_SOURCE=bt_ladder` the rank roles
come off; with `RANK_SOURCE=roles` the linked ranks are dropped and pushed to the server. Afterwards everyone
can `/linkme` or apply for the whitelist again. It doesn't touch server accounts or the whitelist role:
remove those separately. Anything other than `UNLINK ALL` in `confirm` changes nothing.

The whitelist form asks for username, password and SteamID only (no character lore question).

### Whitelist card buttons

Once a request is approved, its card in the approval channel has four admin buttons:

- **Change Username:** Project Zomboid has no RCON command to rename an account, so the bot adds the new account and then removes the old one. **PZ saves characters per username, so the player starts a new character.** The Discord link moves to the new name.
- **Change Password:** removes and re-adds the account with the new password. If re-adding fails, the old password is put back.
- **Check Status:** the account on the server whitelist (SteamID, access level, last connection, banned), whether the player is in game, and their Discord link.
- **Delete Account:** asks for a reason, then:
  - deletes the account (`removeuser` removes its row from the server's account database, `db/<server>.db`; `removeSteamID` drops its SteamID) and checks the row is really gone (the reply warns if it still shows);
  - unlinks the Discord account from it, so `/myrank` and the rank role stop and the member can apply again;
  - takes the whitelist role away (below).

  `/whitelistremove <username>` does the same for an account without a request card.

  The **character** is not deleted: Project Zomboid keeps it in the world's `Saves/Multiplayer/<world>/players.db`, which `removeuser` doesn't touch and the bot can't safely edit while the server runs. If the same username is added again later, that player gets the old character back.

Name and password changes are refused while the player is in game. Both update the CSV and the card, and DM the requester their new login. Cards approved before this version only show Delete Account.

### Whitelist role

Set `WHITELIST_ROLE_ID` to a role's ID and the bot keeps that role in step with the whitelist:

- **Approve** gives it to the requester;
- **Delete Account** takes it away from the requester;
- `/whitelistadd ... member:@someone` gives it to that member (without `member` no role changes);
- `/whitelistremove <username>` takes it from whoever requested that username, or, if no request is on record, whoever is linked to it;
- `/whitelistrolesync` (admin) gives it to everyone whose request is approved and not deleted, so players approved before the role existed get it too. It only adds the role, never removes it.

Change Username and Change Password keep the role. The admin's reply says what happened to the role (given, already had it, not in the server, …). The bot needs the **Manage Roles** permission, and its own role must sit above the whitelist role in Server Settings → Roles; otherwise Discord refuses and the reply says so. `0` (the default) turns this off.

### Leaderboards

`/leaderboard` posts a picture with the leader of every board. The menu under it opens one board; the buttons change the
time (today, week, month, season, all time). One board shows ten places at a time, for players or factions, for a named
time, a closed week of the Reputation ranking or your own dates. `/stats` shows a player's
[record](#survivor-cards); without a name it is your own (`/linkme` first). Its buttons, or a period, open the player
card: every figure with its place, a graph by day, past lives and the last weeks.

- A click on a message in a channel answers only the one who clicked. **Show in channel** on that answer posts it for
  everyone (once per 20 seconds a person). **Text** gives the same numbers as plain text.
- Days are Philippine time (UTC+8), weeks start on Monday, as in the in-game Chronicle. Each picture says the exact
  dates, "so far" or "final", and how old the numbers are.
- This week's Reputation is Barangay Tales' own ranking, and a closed week is its final list; the bot adds up neither.
  Deeds come from the same export. Everything else is BLib2's leaderboard store.
- PvP victims, player keys and Steam IDs are never shown. Money is only on the survivor cards.
- The bot copies the numbers over SFTP every two minutes into `bot/leaderboards.db`, so the panels also work while the
  game server is off. Only files that changed are read, and each is checked by size and checksum.
- On a new season or a restored backup the bot stops copying, tells staff once and keeps showing what it has.
  `/leaderboardsync action:Continue` goes on; `/seasonreset` agrees to the next new season by itself. Old seasons stay.
- With `LEADERBOARD_CHANNEL_ID` set, one message shows this week's leaders and is brought up to date every 10 minutes.
  With `WEEKLY_WINNERS_CHANNEL_ID` (or that channel) set, the winners of a closed week are posted once.

The death number on a death card is the deaths in the copied files plus the ones the bot logged after those files' time.

### Survivor cards

Cards drawn as things from the barangay, with the player's character in 3D.

- **`/stats`**: the resident's record. Your own is shown only to you, with skills, traits and wallet; **Show in channel**
  posts it as you see it. Others see your figures but not those three, unless you press **Let others see my skills and wallet**.
- **`/whoami`**: the barangay ID: the title worn in Barangay Tales 2, how many have it, and the next one.
- **`/scoreboard`**: six boards of the season. **`/economy`**: the ten fullest wallets; **My place** answers only you.
  Amounts stay hidden while BLib2 Economy hides them in the game.
- **At a death** the memorial card is posted instead of the certificate (`/disable memorial_cards` brings the certificate
  back). It names the nearest town, never a position, and never who did it.
- **Milestones** go to `MILESTONE_CHANNEL_ID`, at most five every two minutes. What players had reached before the bot
  first looked is not announced.
- Each person can have one new card drawn every 30 seconds. A card that was already drawn comes at once.

Who is on the picture, the first that there is:

1. the design the player put on their cards in the [survivor studio](#survivor-studio) (**Use on my cards**);
2. the character as BLib2 wrote it: body, hair, clothes, what is in the hands (on a memorial: as it died);
3. a simple survivor the bot makes up: plain clothes, always the same for the same player. The death log's gender and
   occupation are used where they are known; the rest is not what the character really looks like.

Only without the art folders (below), or when drawing fails, it is the Discord picture or the first letter of the name.

Where the parts come from: figures from the leaderboards, titles from Barangay Tales 2's export, clothes, skills and traits
from BLib2's `characters/` files, wallets from BLib2 Economy's `economy.json`. Until the server writes the last two, cards
show simple survivors, "not on record yet" and "not known", and `/economy` says that
it has no numbers.

**To draw characters** the bot needs its own copy of the game's and the clothing mods' art. It is other people's art: keep
it private and out of this public repository. On a PC with the game:

```bash
python scripts/pack_survivor_art.py <somewhere>/survivor.art.zip <mod's media folder> <game's media folder>
```

Unpack it on the VPS outside the checkout and set `SURVIVOR_ART_DIRS=<there>/1;<there>/2` (numbered in the order you gave).
Do it again after a game or clothing update. A process of its own draws, at low priority, one picture at a time; it uses
up to about 350 MB and ends after ten quiet minutes. Drawn people are kept in `bot/survivor_cache/`.

An update from an older bot needs `bot/.venv/bin/pip install -r bot/requirements.txt` (numpy is new). Without it the
certificates and the player card with the graph are shown as before.

### Survivor studio

Dress and pose a survivor, turn it, try it on a card, save up to 20 designs and post the picture in the channel. It opens
with the player's own survivor. **Use on my cards** puts the design and its pose on all their cards (they must be linked,
`/linkme`); **Go back to my character's look** takes it off. **Customize my look** on `/whoami` and on your own `/stats`
opens it too. It works on phones, in narrow panes and on a desktop. It needs `SURVIVOR_ART_DIRS` and is off until `STUDIO_PORT` is set.

1. `STUDIO_PORT=8790`. The bot listens on `127.0.0.1` only. Put an HTTPS address in front of it (a reverse proxy such as
   Caddy or nginx, or a tunnel).
2. **As a private link:** `STUDIO_PUBLIC_URL=https://<that address>`. `/studio` answers with a button only you see. The
   link works once, within ten minutes, and opens in the browser.
3. **Inside Discord (an Activity):** in the [Developer Portal](https://discord.com/developers/applications), on the bot's
   application: **Activities → Settings**: turn on Activities and tick iOS and Android; **Activities → URL Mappings**: `/`
   → the address without `https://`; **OAuth2**: add the redirect `https://127.0.0.1` and copy the **Client Secret** into
   `DISCORD_CLIENT_SECRET`. Then `STUDIO_ACTIVITY=true` and restart. Discord opens an Activity that is not published only
   for the application's developer team; keep `STUDIO_PUBLIC_URL` set, it is used when the Activity cannot be opened.

**First on the test bot, with the private link.** On the VPS, in the test checkout (`develop`):

1. `bot/.venv/bin/pip install -r bot/requirements.txt` (numpy).
2. Unpack the art zip outside the checkouts, for example `/opt/survivor-art` (live and test can share it).
3. Point a name at the VPS, for example `studio-test.<your domain>`, and let [Caddy](https://caddyserver.com/docs/install)
   get the certificate (ports 80 and 443 must be open). `/etc/caddy/Caddyfile`:

   ```
   studio-test.example.com {
       reverse_proxy 127.0.0.1:8791
   }
   ```

4. In the test bot's `config.env` (leave `STUDIO_ACTIVITY=false`; the live bot later gets another port and name):

   ```
   SURVIVOR_ART_DIRS=/opt/survivor-art/1;/opt/survivor-art/2;/opt/survivor-art/3
   STUDIO_PORT=8791
   STUDIO_PUBLIC_URL=https://studio-test.example.com
   ```

5. Restart the test bot. The log says `[Studio] Serving on 127.0.0.1:8791`. Then `/studio` in Discord.

Only members of the server get in. A picture is posted only in the channel the studio was opened from, where that member
may post pictures themself, once a minute. The same studio runs on your own PC with
`python scripts/survivor_studio.py --media <mod's media folder> <game's media folder>`.

### Weekly RP leaderboard

`/rpleaderboard [board] [limit]` (default 10 places, max 25) reads the export
that the Barangay Tales mod writes every 5 to 10 minutes. It posts two embeds,
players then factions; `board` shows only one of them. The players embed shows:

- this week's Reputation Points (RP) standings. RP comes from wealth, zombie kills, quests and event wins.
- the title each top-5 place earns when the week ends (Monday 00:00 GMT+8): Legendary, Elite, Master, Veteran, Rising Survivor. Winners hold the title for the following week.
- last week's winners and the titles they were actually granted.
- each player's fire rank (the same stars BT's in-game leaderboard shows, see below).
- the zombies each player killed this week and, from Barangay Tales 2 after 2.0.0, with their current character (the game's own counter): `🧟 12 this week (340 this character)`. An older export gives the week's kills only.

The factions embed shows the same for factions:
this week's Faction Reputation standings with member counts, the faction title
each top-5 place earns (Legendary, Elite, Master, Veteran, Rising Faction; every
member may wear it next week), and last week's faction title holders.

Barangay Tales v2 writes the export through BLib2 to
`Lua/BLib2/mods/barangaytales2/progression.json`; the bot reads only that file
(Barangay Tales v1's paths are not read). `BT_PROGRESSION_PATH` overrides it.

The export doesn't contain the place → title tables, so the bot keeps copies in
`DEFAULT_WEEKLY_TITLES` and `DEFAULT_FACTION_TITLES` (`bot/bt_progression.py`).
If BT's `Config.WeeklyRanking.titles` or `.factionTitles` change, update those
copies too. Holders may rename their title in game; the bot shows the configured
name (the export only carries that).

### Reputation board poster

`/repboard [board] [period]` draws the top 5 on the PZ Tambayan "Reputation
Ranking" poster: survivors, factions, or both (default, two images), for this
week's RP (default), last week's winners, or all-time Reputation. Last week's
winners are the top 5 of the last finalized week, with their RP that week and
the weekly title they were granted on the ribbon. Each row shows:

- the Discord avatar of the player linked with `/linkme` (a faction shows up to
  four linked members, highest Reputation first); "no photo" when unlinked
- the in-game (PZ) username, or the faction name
- on the ribbon, the title the player wears in game (else their Reputation
  rank); for a faction, the weekly faction title it holds (else its rank)
- the score, with a bar relative to 1st place

Each place is painted in the colour of the fire rank it holds in game: 1st
Inferno (red), 2nd Blaze (cyan), 3rd Flame (yellow), 4th Cinder (violet), 5th
Spark (blue), from `ranks.RANKS`.

The template (`assets/reputation-board.png`, plus `-tint.png` and `-ribbon.png`)
is made from the source art by `scripts/build_reputation_board.py`. If you
re-run it or swap the art, re-check the row coordinates (`ROWS`) in both the
script and `rep_board.py`.

### Ranks from the reputation ladder

With `RANK_SOURCE=bt_ladder` (the default), in-game ranks (chat name colours)
follow the same weekly ladder instead of Discord roles. These are the fire
ranks BT itself shows on its leaderboard (`Notebook.fireTier`), and BT colours
them with the same Jeeve's Integration `RankColor_n` palette:

| Ladder position | Rank |
|---|---|
| Last week's 1st (Legendary Survivor), while they still hold the title | 6 Inferno |
| 2nd (Elite) | 5 Blaze |
| 3rd (Master) | 4 Flame |
| 4th (Veteran) | 3 Cinder |
| 5th (Rising) | 2 Spark |
| Any RP earned this week | 1 Fuel |

Every player on the ladder gets a rank, linked to Discord or not. The bot
re-reads the export every 5 minutes and writes `jeeves_ranks.lua` only when a
rank changed; `/syncranks` forces it. `/setrank` still works but the next
ladder sync replaces it. With `RANK_LADDER_ROLES=true`, members linked with
`/linkme` also get the matching `RANK_n` Discord role and lose the other rank
roles (needs Manage Roles, bot role above the rank roles), so `/myrank` shows
the ladder rank too. `RANK_SOURCE=roles` restores the old role-based ranks.

## Setup

### 1. Discord application

1. [Discord Developer Portal](https://discord.com/developers/applications) → **New Application**.
2. **Bot** → **Reset Token**. The token is `DISCORD_TOKEN`.
3. Turn on all three **Privileged Gateway Intents** (Presence, Server Members, Message Content). The bot uses `Intents.all()`.
4. **OAuth2 → URL Generator**: scopes `bot` **and** `applications.commands`; permissions Send Messages, Embed Links, Attach Files, Manage Messages, Read Message History, Manage Roles (rank roles and the whitelist role). Open the URL to invite the bot.
5. Turn on Developer Mode in Discord (Settings → Advanced) to copy channel and role IDs.

### 2. Game server

- **RCON:** `RCONPort` and `RCONPassword` in the server `.ini`. On Indifferent Broccoli the RCON port is the game port + 1.
- **SFTP:** read and **write** on `Lua/` (bridge features), read on `Logs/`, `Server/`, `db/` and the Workshop folder. Without write access only the read-only features work (dashboard, tracking, roster).
- **Mods:** install the ones for the features you want (see the Features table).
- **Siege Night with Barangay Tales 2:** BT2 adds its own sections to the bridge's status file. After each siege night the bot posts a **Siege Night #NN Results** card (no ping): the top killers, who survived the whole night (from the start hour to dawn), who came late and stayed, and who died or left. The "tonight" notice carries the siege number. While a night is on, each poll (15 s) posts who fell or left since the last one (one card, no ping; anyone already out when the bot starts is not posted). `/siegestatus` adds, during a siege, everyone still standing with their kills and who died or left; and always the all-sieges leaderboard (top killers, most nights survived), the world's total zombie kills and the last siege. Without BT2 nothing changes.
- **PZ 42.23 and newer** keep each mod's files in `Zomboid/mod_storage/<mod id>/` instead of `Lua/`. The bot reads each file where its mod keeps it (the mod's folder, else the old `Lua/` file, as the game does) and writes its command, chat and rank files into the mod's folder, where the mod reads them. `GAME_STORAGE=auto` (default) switches once `mod_storage/` exists on the server; set `GAME_STORAGE=mod_storage` on a 42.23 server and `lua` to pin the old layout. `SFTP_MOD_STORAGE_DIR` (default `{SFTP_ZOMBOID_ROOT}/mod_storage`); `MOD_STORAGE_IDS` changes an owner's mod id (WIP test server: `blib2=blib2-wip,blib2_admin=blib2-admin-wip`). Owners: BLib2 core (`blib2_discord_*`, `siege_night_*`, `BLib2/mods/...`), blib2-admin (`player-death-logging.log`), JeevesIntegration, JeevesDrops, JamiesCollapse, JamiesFortune.
- **BLib2 Admin's Discord bot bridge** (replaces Jeeve's Integration): blib2-admin with the setting *Discord bot bridge* on (default). It writes `Lua/blib2_discord_status.txt` (world, players with positions, item lookups, answers) and reads `blib2_discord_commands.txt`, `blib2_discord_chat.txt` and the bot's `blib2_discord_ranks.txt`. With `GAME_BRIDGE=auto` (default) the bot uses it while that status file is fresh and falls back to Jeeve's files otherwise; `GAME_BRIDGE=blib2` / `jeeves` pins one. The `/give*`, `/heal`, `/unstuck`, `/whisper`, `/finditem`, `/pending`, `/whereis` and `/gameplayers` commands need it; every one is checked on the server and kept in BLib2's staff log under the Discord name. In game the alert sounds are the game's own (6; Jeeve's 7-11 map onto them) and the restart / kick countdown lines play them by themselves.
- **Group grants and kits** (`/give`, `/givekit`, `/kits`; needs a blib2-admin with item grants, the bot says so when the server's is older): one private form picks everyone online, a faction or players by name, shows the list, and gives to exactly that list. The public card names who received it and who did not, and why. Every grant has an id the server remembers, so a timeout or a restart never pays twice; a player without an answer is shown as not known and the card settles by itself (it asks for up to 6 hours). A kit is a name and up to 25 kinds of item, given as one package. Kits are kept in `bot/item_kits.json` (back it up), and the server gets a copy so staff can give one in the game (Staff Console > Rewards > Give a kit); players never see them. The kits made in the game are listed too, to preview and give. An optional announcement shows a card and a chat line in the game. `/disable item_grants` turns it all off.
- **Siege Night:** BLib Admin's Siege Night bot bridge replaces the `siege-night-bridge` mod; turn that mod off (while it is on, BLib's bridge stays off). `/siegestart`, `/siegestop` and `/siegeschedule` then show the server's answer: done, or why not (a siege already running, nobody online, a past day, ...). Each command is checked on the server and kept in BLib's staff log under the Discord name.

Indifferent Broccoli layout:

| Path | Contents |
|---|---|
| `/server-data/` | `SFTP_ZOMBOID_ROOT`: `Lua/`, `Logs/`, `Server/`, `db/` |
| `/server-data/Server/pzserver.ini` | server `.ini` (name, MaxPlayers, mods) |
| `/server-data/db/pzserver.db` | known players |
| `/server-files/steamapps/workshop/content/108600` | Workshop mods (`SFTP_MODS_DIR`) |

### 3. Install on the VPS

Python 3.10 or newer. The code lives in `bot/`.

```bash
git clone https://github.com/kponferrada/PZ-Bot.git /opt/pz-tambayan-bot
cd /opt/pz-tambayan-bot
git checkout <release-tag>          # see "Releases" below
cp bot/config.env.example bot/config.env
nano bot/config.env
```

Required keys: `DISCORD_TOKEN`, `DISCORD_GUILD_ID`, `DISCORD_CHANNEL_ID`,
`RCON_PASSWORD`, `SFTP_HOST`, `SFTP_USER`, and `SFTP_PASSWORD` or `SFTP_KEY_PATH`.
The bot refuses to start without them. Set `SFTP_ZOMBOID_ROOT` (and
`SFTP_SERVER_INI`, `SFTP_MODS_DIR` on Indifferent Broccoli). Everything else
is optional and documented in `config.env.example` (for example
`BT_PROGRESSION_PATH` for the Barangay Tales export).

Run once in the foreground to check it:

```bash
cd /opt/pz-tambayan-bot/bot && ./run.sh
```

`run.sh` (Linux) and `run_bot.bat` (Windows) create `.venv` and install
`requirements.txt` on first run. A good start prints
`Bot started up OK — server online/offline`.

### 4. systemd service

```bash
sudo /opt/pz-tambayan-bot/deploy/install-service.sh /opt/pz-tambayan-bot/bot pz-tambayan-bot
```

The script creates the venv, writes `/etc/systemd/system/<name>.service`
(`Restart=always`) and enables it. `deploy/pz-tambayan-bot.service` is a reference
copy of the unit.

```bash
systemctl status pz-tambayan-bot
journalctl -u pz-tambayan-bot -f
```

### 5. Channels and roles

Every `*_CHANNEL_ID` left at `0` falls back to `DISCORD_CHANNEL_ID`.
`STATUS_CHANNEL_ID` and `CHAT_RELAY_CHANNEL_ID` have no fallback: unset means the
feature is off.

| Key | Receives |
|---|---|
| `STATUS_CHANNEL_ID` | the status dashboard (refreshes every 30 s) |
| `CHAT_RELAY_CHANNEL_ID` | chat relay (only the `General` in-game channel) |
| `SERVER_NOTIFICATION_CHANNEL_ID` + `NOTIFY_ROLE_ID` | up/down banners and every restart / mod-update notice |
| `STATUS_NOTICE_CHANNEL_IDS` + `STATUS_NOTICE_ROLE_ID` | extra channels (comma-separated) for the one-line down / back-up notice; empty = off |
| `JOIN_LEAVE_CHANNEL_ID` | join / leave banners |
| `DEATH_LOGS_CHANNEL_ID` | death cards |
| `LEADERBOARD_CHANNEL_ID` | the leaderboard message that updates itself (0 = off) |
| `WEEKLY_WINNERS_CHANNEL_ID` | the weekly winners (0 = the channel above) |
| `LEADERBOARD_STAFF_CHANNEL_ID` | notice that copying the leaderboards stopped (0 = `ADMIN_PANEL_CHANNEL_ID`) |
| `MILESTONE_CHANNEL_ID` | milestone cards (kill titles, days alive) |
| `AIRDROP_CHANNEL_ID` / `AIRDROP_ROLE_ID` | drops and supply events; the role is pinged on drop errors (a personal drop pings its linked player instead) |
| `EVENT_PING_ROLE_ID` | the "Event Pings" role: pinged for supply drop events (0 = `AIRDROP_ROLE_ID`) and Siege Night notices (0 = `SIEGE_ROLE_ID`) |
| `SIEGE_CHANNEL_ID` / `SIEGE_ROLE_ID` | Siege Night (the role only when `EVENT_PING_ROLE_ID` is 0) |
| `JACKPOT_CHANNEL_ID` | Jamie's Fortune jackpots |
| `COLLAPSE_CHANNEL_ID` | Jamie's Collapse announcements |
| `GRANT_CHANNEL_ID` | Public result cards of `/give` and `/givekit` (0 = the channel the command ran in) |
| `WHITELIST_CHANNEL_ID` / `WHITELIST_APPROVAL_CHANNEL_ID` | whitelist button / approval queue |
| `WHITELIST_ROLE_ID` | role given on whitelist approval, taken on account deletion (0 = off) |
| `ADMIN_PANEL_CHANNEL_ID` | admin control panel (`/adminpanel`) |
| `PLAYER_PANEL_CHANNEL_ID` | player panel (`/playerpanel`); the same buttons are on the status card |

`WORKSHOP_UPDATE_CHANNEL_ID` and `WORKSHOP_UPDATE_ROLE_ID` are read but unused.

### Live and test instances

Run two checkouts with two Discord bots and two services. Each has its own
`config.env` (token, channel IDs) and its own local state files; both share the
game server's RCON and SFTP.

```bash
sudo <live-checkout>/deploy/install-service.sh <live-checkout>/bot pz-tambayan-bot-live
sudo <test-checkout>/deploy/install-service.sh <test-checkout>/bot pz-tambayan-bot-test
```

Live tracks a release tag. Test tracks `develop`.

## Releases

Semantic version tags `vX.Y.Z` on `main` (patch = fixes, minor = features,
major = breaking). Work lands on `develop` first.

1. Commit to `develop`, test on the test instance.
2. Merge `develop` into `main`, tag it, push `main` and the tag.
3. On the live VPS: `git fetch --tags && git checkout vX.Y.Z`, then restart the service.

State on 2026-10-04: the newest tag is **`v0.4.1`** (2026-09-13). `origin/main`
has since been fast-forwarded to `develop` without a tag, so it carries about
75 untagged commits (feature toggles, restart rework, death cards, banners,
jackpots, whitelist, …). The next tag should be `v0.5.0`.

## Customizing

| What | Where |
|---|---|
| Dashboard title, icon, banner, player cap, embed vs card | `DASHBOARD_*`, `MAX_PLAYERS`, `STATUS_MODE` in `config.env` |
| Banner images | `ANNOUNCE_*_IMAGE` in `config.env`; files in `bot/assets/` |
| Join / leave / death wording | `player_tracker.py`, `death_log.py` |
| Death certificate art | `bot/assets/death-certificate-source.webp` → `python scripts/build_death_certificate.py` (needs numpy + opencv) → `death-certificate.png`; field positions in `death_card.py` |
| Rank names and colours | `RANKS` in `bot/ranks.py` (one table for /myrank, /setrank, /listlinks and /repboard; must match the server's `JeevesIntegration.RankColor_n`), Discord role names in `RANK_1..6` (config) and `ROLE_TO_RANK` in `rank_sync.py` |
| Chat relay emojis | BLib2's `tools/kit/fluent_emoji.py`, then run it with `--bot <this repo>/bot` (Microsoft Fluent Emoji, MIT, `bot/assets/chat_emoji/LICENSE`). The bot uploads them as its own emojis at start |
| Item icons in the chat relay (optional) | On a PC with the game and the server's mods, in BLib2: `python tools/item_icons.py --items blib2_items.txt` (the list is on the game server, beside `blib2_discord_status.txt`). Put the `build/blib2_item_icons.zip` it makes beside that list, or into `bot/` as `item_icons.zip`. Never commit it: the pictures are the game's and the mod authors' |
| Relayed chat channels | `RELAY_CHAT_TYPES` in `chat_relay.py` |
| Emoji | `EMOJI_*` in `config.env` |

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| `Failed to load server_status: ModuleNotFoundError: PIL` | Pillow missing: `bot/.venv/bin/pip install -r requirements.txt` |
| `SFTP connect failed … port 22` | wrong `SFTP_HOST`/`SFTP_PORT`, or outbound port blocked |
| `Forbidden` / `50001` when syncing commands | bot invited without `applications.commands`; re-invite |
| Every player shows as new | `SFTP_SERVER_DB` wrong or unreadable; look for `[PlayerTracker] Cannot read …` / `Seeded N known player(s)` in the log |
| No @-mention on announcements | `NOTIFY_ROLE_ID` (or the event `*_ROLE_ID`) is `0` |
| `[Survivors] numpy is not installed` | `bot/.venv/bin/pip install -r requirements.txt` |
| Survivor cards show Discord pictures, not people | `SURVIVOR_ART_DIRS` is empty or wrong |
| The person on a card does not look like the character | the server has no `characters/` files yet: it is the made-up simple survivor |
| `/studio`: "not set up on this server yet" | needs `STUDIO_PORT`, the art folders, and `STUDIO_PUBLIC_URL` or `STUDIO_ACTIVITY=true` with the client secret |
| `previous command not consumed after 5s` | the mod that reads that bridge file is missing or not polling |

## Security

- `bot/config.env` holds the Discord token, RCON password and SFTP credentials. `*.env` is gitignored; never commit it.
- SFTP host keys are not verified (`known_hosts=None` in `sftp_client.py`).
- The whitelist stores applicants' game passwords in plain text in `whitelist_requests.csv` and shows them in the approval channel. Restrict that channel and the bot host.
- The studio (`STUDIO_PORT`) is the bot's only web server. Leave `STUDIO_BIND` at `127.0.0.1` and reach it over HTTPS only. It serves its page to anyone who has the address, everything else after sign-in.
- The systemd unit runs as `root`. Change `User=` to run it unprivileged.

## License

MIT, derived from [StewBagger/Jeeves](https://github.com/StewBagger/Jeeves). See [`LICENSE`](LICENSE).
