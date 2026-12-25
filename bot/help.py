"""help.py — `/help` command listing all bot commands grouped by purpose."""

import discord
from discord import app_commands
from discord.ext import commands
from checks import admin_only

# Command guide, grouped by category. `[admin]` marks role-gated commands.
_COMMANDS: dict[str, list[tuple[str, str]]] = {
    "🖥️ Server Status & Info": [
        ("/hello", "Health check — the bot replies if it's alive. [admin]"),
        ("/online", "Check whether the game server is online. [admin]"),
        ("/players", "List players currently connected. [admin]"),
        ("/playerlist", "Everyone who has ever joined (+ session counts). [admin]"),
        ("/modlist", "List the server's Workshop mods as Mod Name - Workshop page, plus the list as a file. [admin]"),
        ("/features", "List notification features and their on/off state."),
        ("/onlineplayers", "List the players online right now (private answer)."),
    ],
    "🔧 Server Control": [
        ("/stop", "Graceful shutdown (RCON save + quit). [admin]"),
        ("/restart", "Force a server restart (announcement + countdown: save T-1:30, kick T-1min). [admin]"),
        ("/restartnow", "Immediate restart: announce + save now, kick players in 30s, then quit. [admin]"),
        ("/maintenance [reason] [minutes] [end]", "Restart countdown and kick, but no restart: the server stays up for a console restart. [admin]"),
        ("/deferrestart <minutes>", "Defer a running or upcoming restart; it resumes by itself when the time is up. [admin]"),
        ("/cancelrestart [restore]", "Cancel a scheduled or admin restart, or skip the next scheduled one (mod-update restarts can only be deferred). [admin]"),
        ("/restartstatus", "Running restart, deferral, next scheduled restarts and skips. [admin]"),
        ("/kickall [reason] [cancel]", "Warn everyone in game, then kick all online players 1 minute later. [admin]"),
        ("/msg <message>", "Broadcast a red-alert message to all players in-game. [admin]"),
        ("/announce <kind>", "Post a server banner (up / restarting / down / modupdate). [admin]"),
        ("/playsound <sound> [message]", "Play an alert sound for all players (BLib2 Admin or Jeeve's Integration). [admin]"),
        ("/teleport <player1> <player2>", "Teleport player1 to player2's location. [admin]"),
        ("/forcemodupdate", "Force a mod-update restart now. [admin]"),
    ],
    "🎒 In game (BLib2 Admin bridge)": [
        ("/giveitem <player> <item> [count] [offline]", "Give items; offline holds them for the next login. [admin]"),
        ("/give <item> [count] [faction]", "Give an item to everyone online, a faction or picked players, with a public result card. [admin]"),
        ("/givekit <kit> [faction]", "Give a kit, as one package each, to a group of players. [admin]"),
        ("/kits", "List, make, edit, preview and delete kits. [admin]"),
        ("/finditem <query>", "Search item ids for /give and /giveitem. [admin]"),
        ("/givexp <player> <perk> <amount> [offline]", "Give skill XP. [admin]"),
        ("/givetokens <player> <amount> [offline]", "Give wallet tokens (needs a wallet mod). [admin]"),
        ("/pending <player>", "Items / XP / tokens still waiting for a player. [admin]"),
        ("/heal <player>", "Fully heal an online player. [admin]"),
        ("/unstuck <player>", "Move a stuck player to the nearest free square. [admin]"),
        ("/whisper <player> <message>", "A private message in one player's chat. [admin]"),
        ("/gameplayers", "Online players with positions, from the game. [admin]"),
        ("/whereis <player>", "Where an online player is. [admin]"),
    ],
    "🛡️ In game (admin commands)": [
        ("/tpto <player> <x> <y> [z]", "Teleport a player to coordinates. [admin]"),
        ("/godmode <player> [on]", "God mode on / off. [admin]"),
        ("/invisible <player> [on]", "Invisible to zombies on / off. [admin]"),
        ("/noclip <player> [on]", "Walk through walls on / off. [admin]"),
        ("/kick <player> [reason]", "Kick a player. [admin]"),
        ("/ban <player> [reason] [ip]", "Ban a player (and their IP). [admin]"),
        ("/unban <player>", "Lift a ban. [admin]"),
        ("/horde <count> [player]", "Spawn a horde near a player. [admin]"),
        ("/weather <action> [intensity]", "Start rain / storm, stop rain / all weather. [admin]"),
        ("/chopper [player]", "Send the helicopter event. [admin]"),
        ("/addvehicle <vehicle> <player>", "Spawn a vehicle next to a player. [admin]"),
        ("/save", "Save the world now. [admin]"),
        ("/gamecmd <command>", "Run any in-game admin command as typed in game (not quit). [admin]"),
    ],
    "👥 Players & Ranks": [
        ("/setaccesslevel <player> <level>", "Set a player's server access level. [admin]"),
        ("/setrank <username> <rank>", "Set a player's in-game rank (chat name colour). [admin]"),
        ("/syncranks", "Rebuild the rank file from the reputation ladder (or linked members' roles). [admin]"),
        ("/linkname <member> <username>", "Link a Discord user to their PZ username. [admin]"),
        ("/unlinkname <member>", "Remove a user's Discord-to-PZ link. [admin]"),
        ("/unlinkall confirm:UNLINK ALL", "Remove every Discord-to-PZ link (season reset); keeps a backup file. [admin]"),
        ("/listlinks", "List all Discord-to-PZ username links. [admin]"),
        ("/linkme <username>", "Link your Discord account to your PZ username."),
        ("/unlinkme", "Remove your own Discord-to-PZ link. [admin]"),
        ("/myrank", "Show your in-game rank and chat colour."),
    ],
    "📊 Stats & Leaderboards": [
        ("/leaderboard [board] [period]", "The leader of every board, or one board: players or factions, today to all time, a past week or your own dates."),
        ("/stats [player] [period]", "A player's record: figures with places, skills and traits. Your own is shown only to you. With a period: the graph by day."),
        ("/whoami [player]", "The barangay ID: the title a player wears, how many have it, and the next one."),
        ("/scoreboard", "The notice board: the season's leaders on six boards."),
        ("/economy", "The treasury: the fullest wallets and where the money is (needs BLib2 Economy's file)."),
        ("/studio", "The survivor studio: dress and pose a survivor, and share the picture."),
        ("/leaderboardsync [action]", "The bot's copy of the leaderboards: how fresh it is, or Continue after a new season or a restored backup. [admin]"),
        ("/rpleaderboard [board] [limit]", "Barangay Tales weekly RP leaderboard (players and factions) + the title each top-5 place earns."),
        ("/repboard [board] [period]", "Barangay Tales reputation board poster: top 5 survivors and/or factions: this week, last week's winners or all time."),
    ],
    "📝 Whitelist": [
        ("/whitelistsetup", "Post the whitelist application button into the whitelist channel. [admin]"),
        ("/whitelist", "Open the whitelist request form."),
        ("/whitelistadd <username> <password> <steamid> [member]", "Manually add a user to the whitelist; gives `member` the whitelist role. [admin]"),
        ("/whitelistmodify <username> <steamid> [new…]", "Modify a whitelisted user's password/username/SteamID. [admin]"),
        ("/whitelistlist", "List all whitelisted users. [admin]"),
        ("/whitelistremove <username> [reason]", "Delete a server account: unlink it from Discord and take the whitelist role. [admin]"),
        ("/whitelistclear confirm:CLEAR WHITELIST [reason]", "Remove the server account of every approved request (staff kept): marks the requests deleted, unlinks them and takes the whitelist role. [admin]"),
        ("/whitelistrolesync", "Give the whitelist role to everyone with an approved request. [admin]"),
        ("/whitelistcancel <member> [reason]", "Cancel a member's pending whitelist request so they can apply again. [admin]"),
    ],
    "🌙 Siege Night (Siege Night mod)": [
        ("/siegestatus", "Show current Siege Night status. [admin]"),
        ("/siegestart", "Force a siege night to start immediately. [admin]"),
        ("/siegestop", "Stop the active siege. [admin]"),
        ("/siegeschedule <day>", "Change the next siege night day. [admin]"),
    ],
    "📦 Airdrops & Events (Jeeve's Drops)": [
        ("/airdrop [player] [crate]", "Trigger an airdrop. [admin]"),
        ("/airdropstatus", "Show airdrop status. [admin]"),
        ("/supplyevent", "Trigger a supply event. [admin]"),
        ("/supplyeventstatus", "Show supply event status. [admin]"),
    ],
    "🗓️ Seasons": [
        ("/seasonreset <season> confirm:RESET SEASON", "Start a new season: archive the bot's deaths, known players, whitelist requests and links, then start them empty; remove the approved whitelist accounts and take the whitelist and rank roles. [admin]"),
        ("/seasoninfo", "The current season and the archived ones. [admin]"),
    ],
    "🔔 Notifications": [
        ("/enable <feature>", "Enable a notification feature. [admin]"),
        ("/disable <feature>", "Disable a notification feature. [admin]"),
    ],
    "🎛️ Admin Panel": [
        ("/adminpanel", "Post the admin control panel: every admin command as a button, grouped by function. [admin]"),
        ("/playerpanel", "Post the player panel (rank, online players, link, stats, leaderboards, rep board, whitelist); five of them are under the status card. [admin]"),
    ],
}


class HelpCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="help", description="List all bot commands and their purposes (admins only).")
    @admin_only()
    async def cmd_help(self, interaction: discord.Interaction) -> None:
        embed = discord.Embed(
            title="📖 PZ Tambayan Bot — Command Guide",
            description=(
                "Everything the bot can do, grouped by purpose. Commands marked "
                "`[admin]` require the admin role."
            ),
            colour=discord.Colour.blurple(),
        )
        for category, cmds in _COMMANDS.items():
            value = "\n".join(f"`{name}` — {desc}" for name, desc in cmds)
            embed.add_field(name=category, value=value, inline=False)
        embed.set_footer(text="Use /features to see which notification features are currently enabled.")
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(HelpCog(bot))
    print("[Help] Extension loaded.")
