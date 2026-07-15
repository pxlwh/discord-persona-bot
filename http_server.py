import asyncio
import logging
import traceback

import aiohttp.web
import discord
from nacl.signing import VerifyKey
from nacl.exceptions import BadSignatureError

from config import DISCORD_PUBLIC_KEY, OWNER_ID, PERSONA
from utils import colors_db

logger = logging.getLogger("bot.http")

# Embed accent. Discord embeds take an int, not a hex string.
EMBED_COLOR = 0x00FF00


def verify_signature(signature: str, timestamp: str, body: bytes) -> bool:
    try:
        key = VerifyKey(bytes.fromhex(DISCORD_PUBLIC_KEY))
        key.verify(timestamp.encode() + body, bytes.fromhex(signature))
        return True
    except (BadSignatureError, Exception):
        return False


async def handle_interaction(request: aiohttp.web.Request) -> aiohttp.web.Response:
    bot = request.app["bot"]

    signature = request.headers.get("X-Signature-Ed25519", "")
    timestamp = request.headers.get("X-Signature-Timestamp", "")
    body = await request.read()

    if not verify_signature(signature, timestamp, body):
        return aiohttp.web.Response(status=401, text="Invalid signature")

    payload = await request.json()
    interaction_type = payload.get("type")

    # PING
    if interaction_type == 1:
        logger.info("Received PING from Discord")
        return aiohttp.web.json_response({"type": 1})

    # APPLICATION_COMMAND
    if interaction_type == 2:
        asyncio.create_task(_dispatch_command(bot, payload))
        return aiohttp.web.json_response({"type": 5})

    # MESSAGE_COMPONENT — buttons
    if interaction_type == 3:
        return await _handle_component(bot, payload)

    return aiohttp.web.json_response({"type": 5})


async def _dispatch_command(bot, payload: dict):
    data = payload.get("data", {})
    command_name = data.get("name", "")
    raw_options = data.get("options", []) or []

    # Drill into subcommand if present (single-level group like /mod kick).
    sub_name = ""
    flat_options: list[dict] = raw_options
    if command_name == "mod" and raw_options and raw_options[0].get("type") == 1:
        sub_name = raw_options[0].get("name", "")
        flat_options = raw_options[0].get("options", []) or []

    options = {o["name"]: o["value"] for o in flat_options}
    app_id = payload["application_id"]
    token = payload["token"]
    guild_id = payload.get("guild_id")
    user_id = (
        payload["member"]["user"]["id"]
        if "member" in payload
        else payload.get("user", {}).get("id", "0")
    )
    channel_id = payload.get("channel_id")

    logger.info(f"HTTP /{command_name}{f' {sub_name}' if sub_name else ''} from {user_id} opts={options}")

    webhook = discord.Webhook.partial(
        id=int(app_id), token=token, session=bot.session
    )

    try:
        if command_name == "mod":
            result = await _run_mod(bot, sub_name, options, payload, guild_id, channel_id)
        else:
            result = await _run_command(bot, command_name, options, guild_id, user_id, channel_id)
        if result is None:
            pass
        elif isinstance(result, discord.Embed):
            await webhook.send(embed=result)
        elif isinstance(result, tuple) and len(result) == 2 and isinstance(result[1], (int, float)):
            msg = await webhook.send(str(result[0]), wait=True)
            asyncio.create_task(_delayed_delete(msg, float(result[1])))
        else:
            await webhook.send(str(result))
    except Exception as e:
        logger.error(f"HTTP command dispatch error: {e}\n{traceback.format_exc()}")
        try:
            await webhook.send(PERSONA.reply("error_generic"))
        except Exception:
            pass


async def _run_command(bot, name: str, options: dict, guild_id, user_id, channel_id) -> str | discord.Embed:
    """Slash command bodies for the HTTP path.

    These mirror the cogs' slash commands rather than reusing them: a cog command
    wants a live discord.Interaction, and here we only have a signed JSON payload
    and a webhook token. Both paths pull their wording from the persona, so they
    can't drift in voice.
    """
    from cogs.dice import roll_dice
    from cogs.reminders import humanize_duration, parse_duration
    from utils.history import clear_user_history

    if name == "roll":
        result = roll_dice(options.get("dice", ""))
        return result if result is not None else PERSONA.reply("dice_invalid")

    elif name == "mood":
        mood = bot.mood_state.current or PERSONA.default_mood
        return PERSONA.reply("mood_report", name=PERSONA.name, mood=mood)

    elif name == "forget":
        clear_user_history(int(user_id))
        return PERSONA.reply("forget")

    elif name == "remind":
        reminder = options.get("reminder", "")
        secs = parse_duration(options.get("when", ""))
        if secs is None:
            return "I couldn't parse that time. Try something like `2h`, `30m`, or `1d2h30m`."
        reminders_cog = bot.get_cog("RemindersCog")
        if reminders_cog:
            reminders_cog.add_reminder(
                int(user_id), int(channel_id) if channel_id else None, reminder, secs
            )
        return PERSONA.reply("reminder_set", text=reminder, human=humanize_duration(secs))

    elif name == "stats":
        if not guild_id:
            return PERSONA.reply("guild_only")
        guild = bot.get_guild(int(guild_id))
        if not guild:
            return PERSONA.reply("guild_missing")
        text_ch = sum(1 for c in guild.channels if isinstance(c, discord.TextChannel))
        voice_ch = sum(1 for c in guild.channels if isinstance(c, discord.VoiceChannel))
        embed = discord.Embed(title=f"\U0001f4ca {guild.name}", color=EMBED_COLOR)
        embed.add_field(name="Members", value=str(guild.member_count or 0), inline=True)
        embed.add_field(
            name="Channels", value=f"{text_ch} text \u00b7 {voice_ch} voice", inline=True
        )
        embed.add_field(name="Roles", value=str(len(guild.roles) - 1), inline=True)
        embed.add_field(
            name="Boosts",
            value=f"{guild.premium_subscription_count or 0} (tier {guild.premium_tier})",
            inline=True,
        )
        embed.add_field(
            name="Created", value=f"<t:{int(guild.created_at.timestamp())}:R>", inline=True
        )
        embed.set_footer(text=PERSONA.reply("stats_footer"))
        return embed

    else:
        return f"Unknown command `/{name}`."


async def _handle_color_pick(bot, payload: dict, custom_id: str) -> None:
    """User clicked a color button — strip their other palette roles in
    this guild and assign the picked one. Toggle: clicking the same one
    again removes it."""
    try:
        idx = int(custom_id.rsplit("_", 1)[-1])
    except ValueError:
        return
    guild_id = payload.get("guild_id")
    if not guild_id:
        return
    user_id = (
        payload["member"]["user"]["id"] if "member" in payload
        else payload.get("user", {}).get("id", "0")
    )
    row = colors_db.get(str(guild_id), idx)
    if not row or not row.get("role_id"):
        return
    target_role_id = int(row["role_id"])
    palette_role_ids = colors_db.all_role_ids_for(str(guild_id))

    g = bot.get_guild(int(guild_id))
    if g is None:
        try:
            g = await bot.fetch_guild(int(guild_id))
        except Exception as e:
            logger.warning("color guild fetch failed: %s", e)
            return
    member = g.get_member(int(user_id))
    if member is None:
        try:
            member = await g.fetch_member(int(user_id))
        except Exception as e:
            logger.warning("color member fetch failed: %s", e)
            return

    user_palette_role_ids = {r.id for r in member.roles if r.id in palette_role_ids}
    target_role = g.get_role(target_role_id)
    if target_role is None:
        return

    try:
        if target_role_id in user_palette_role_ids:
            # toggle off
            await member.remove_roles(target_role, reason="color toggle off")
        else:
            # remove other palette roles, then add target
            others = [g.get_role(rid) for rid in user_palette_role_ids if rid != target_role_id]
            others = [r for r in others if r is not None]
            if others:
                await member.remove_roles(*others, reason="color swap")
            await member.add_roles(target_role, reason="color pick")
    except Exception as e:
        logger.warning("color role swap failed for %s: %s", user_id, e)


async def _purge_msg_cleanup(bot, payload: dict, delay: float) -> None:
    """Delete the @original interaction reply after a delay, via the
    DELETE /webhooks/{app}/{token}/messages/@original endpoint."""
    app_id = payload["application_id"]
    token = payload["token"]
    url = f"https://discord.com/api/v10/webhooks/{app_id}/{token}/messages/@original"
    try:
        await asyncio.sleep(delay)
        async with bot.session.delete(url) as r:
            if r.status >= 400:
                logger.info("purge cleanup DELETE %s: %s", r.status, await r.text())
    except Exception as e:
        logger.info("purge cleanup error: %s", e)


async def _delayed_delete(msg, delay: float) -> None:
    try:
        await asyncio.sleep(delay)
        await msg.delete()
    except Exception as e:
        logger.info("delayed delete skipped: %s", e)


async def _handle_component(bot, payload: dict) -> aiohttp.web.Response:
    custom_id = payload.get("data", {}).get("custom_id", "")

    if custom_id.startswith("color_"):
        asyncio.create_task(_handle_color_pick(bot, payload, custom_id))
        return aiohttp.web.json_response({"type": 6})  # DEFERRED_UPDATE_MESSAGE

    return aiohttp.web.json_response({"type": 6})  # DEFERRED_UPDATE_MESSAGE


async def _modal_followup(bot, payload: dict, content: str) -> None:
    """Edit the deferred interaction response so the 'thinking…' spinner
    clears. PATCH /webhooks/{app_id}/{token}/messages/@original."""
    app_id = payload["application_id"]
    token = payload["token"]
    url = f"https://discord.com/api/v10/webhooks/{app_id}/{token}/messages/@original"
    try:
        async with bot.session.patch(url, json={"content": content[:1900]}) as r:
            if r.status >= 400:
                logger.warning("modal followup PATCH %s: %s", r.status, await r.text())
    except Exception as e:
        logger.warning("modal followup error: %s", e)


# --- /mod ---------------------------------------------------------------

import datetime as _dt
import re as _re

# Discord permission bits
_PERM_KICK_MEMBERS    = 0x2
_PERM_BAN_MEMBERS     = 0x4
_PERM_ADMINISTRATOR   = 0x8
_PERM_MANAGE_CHANNELS = 0x10
_PERM_MANAGE_NICKNAMES = 0x8000000
_PERM_MANAGE_MESSAGES = 0x2000
_PERM_MODERATE_MEMBERS = 0x10_000_000_000


def _has_perm(payload: dict, flag: int) -> bool:
    perms = (payload.get("member") or {}).get("permissions", "0")
    try:
        bits = int(perms)
    except (TypeError, ValueError):
        return False
    if bits & _PERM_ADMINISTRATOR:
        return True
    return bool(bits & flag)


def _parse_duration(s: str) -> int | None:
    """e.g. 30m, 2h, 1d, 1d2h30m → seconds. None on parse fail."""
    if not s:
        return None
    s = s.strip().lower()
    matches = _re.findall(r"(\d+)\s*([smhd])", s)
    if not matches:
        return None
    units = {"s": 1, "m": 60, "h": 3600, "d": 86400}
    return sum(int(n) * units[u] for n, u in matches)


async def _run_mod(bot, sub: str, options: dict, payload: dict,
                   guild_id, channel_id):
    if not guild_id:
        return "*sniffs* mod commands only work in a server."
    g = bot.get_guild(int(guild_id))
    if g is None:
        return "*sniffs* I can't find this server."

    if sub == "purge":
        return await _mod_purge(bot, g, options, payload, channel_id)
    if sub == "kick":
        return await _mod_kick(g, options, payload)
    if sub == "ban":
        return await _mod_ban(g, options, payload)
    if sub == "unban":
        return await _mod_unban(g, options, payload)
    if sub == "timeout":
        return await _mod_timeout(g, options, payload)
    if sub == "untimeout":
        return await _mod_untimeout(g, options, payload)
    if sub == "slowmode":
        return await _mod_slowmode(bot, options, payload, channel_id)
    if sub == "nick":
        return await _mod_nick(g, options, payload)
    return f"unknown subcommand: {sub}"


async def _mod_purge(bot, g, options: dict, payload: dict, channel_id) -> str:
    if not _has_perm(payload, _PERM_MANAGE_MESSAGES):
        return "need `Manage Messages` perm."
    count = int(options.get("count", 0))
    if count < 1 or count > 100:
        return "count must be 1-100."
    chan = bot.get_channel(int(channel_id)) if channel_id else None
    if chan is None:
        try:
            chan = await bot.fetch_channel(int(channel_id))
        except Exception as e:
            return f"channel unreachable: {e}"
    # bot must have Manage Messages + Read Message History on this channel
    me = chan.guild.me if hasattr(chan, "guild") and chan.guild else None
    if me:
        perms = chan.permissions_for(me)
        if not (perms.manage_messages and perms.read_message_history):
            missing = []
            if not perms.manage_messages: missing.append("Manage Messages")
            if not perms.read_message_history: missing.append("Read Message History")
            return f"bot missing perms in this channel: {', '.join(missing)}"
    target_user_id = options.get("user")
    def _check(m):
        if target_user_id:
            return m.author and str(m.author.id) == str(target_user_id)
        return True
    try:
        deleted = await chan.purge(limit=count, check=_check)
    except Exception as e:
        logger.exception("purge failed")
        return f"purge failed: {type(e).__name__}: {e}"
    # Patch the deferred @original message directly (survives even if
    # the deferred placeholder was caught by the purge sweep — Discord
    # accepts late edits to the interaction-response endpoint).
    asyncio.create_task(_modal_followup(bot, payload, f"\U0001f9f9 deleted {len(deleted)} message(s)."))
    asyncio.create_task(_purge_msg_cleanup(bot, payload, 2.0))
    return None  # already handled the response


async def _mod_kick(g, options: dict, payload: dict) -> str:
    if not _has_perm(payload, _PERM_KICK_MEMBERS):
        return "need `Kick Members` perm."
    uid = options.get("user")
    if not uid:
        return "need a user."
    member = g.get_member(int(uid))
    if member is None:
        try:
            member = await g.fetch_member(int(uid))
        except Exception:
            return "user not in this server."
    reason = options.get("reason") or None
    try:
        await member.kick(reason=reason)
    except Exception as e:
        return f"kick failed: {type(e).__name__}: {e}"
    return f"\U0001f97e kicked <@{uid}>" + (f" — {reason}" if reason else "")


async def _mod_ban(g, options: dict, payload: dict) -> str:
    if not _has_perm(payload, _PERM_BAN_MEMBERS):
        return "need `Ban Members` perm."
    uid = options.get("user")
    if not uid:
        return "need a user."
    reason = options.get("reason") or None
    days = int(options.get("delete_days") or 0)
    if days < 0 or days > 7:
        return "delete_days must be 0-7."
    user_obj = discord.Object(id=int(uid))
    try:
        await g.ban(user_obj, reason=reason, delete_message_days=days)
    except Exception as e:
        return f"ban failed: {type(e).__name__}: {e}"
    return f"\U0001f528 banned <@{uid}>" + (f" — {reason}" if reason else "")


async def _mod_unban(g, options: dict, payload: dict) -> str:
    if not _has_perm(payload, _PERM_BAN_MEMBERS):
        return "need `Ban Members` perm."
    raw = (options.get("user_id") or "").strip()
    if not raw.isdigit():
        return "need a numeric user id."
    user_obj = discord.Object(id=int(raw))
    reason = options.get("reason") or None
    try:
        await g.unban(user_obj, reason=reason)
    except discord.NotFound:
        return f"<@{raw}> not banned."
    except Exception as e:
        return f"unban failed: {type(e).__name__}: {e}"
    return f"\U0001f54a unbanned <@{raw}>"


async def _mod_timeout(g, options: dict, payload: dict) -> str:
    if not _has_perm(payload, _PERM_MODERATE_MEMBERS):
        return "need `Moderate Members` perm."
    uid = options.get("user")
    dur = options.get("duration") or ""
    if not uid:
        return "need a user."
    secs = _parse_duration(dur)
    if not secs:
        return "duration must look like `30m`, `2h`, `1d2h30m`."
    if secs > 28 * 86400:
        return "max timeout is 28 days."
    member = g.get_member(int(uid)) or await g.fetch_member(int(uid))
    until = _dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(seconds=secs)
    reason = options.get("reason") or None
    try:
        await member.timeout(until, reason=reason)
    except Exception as e:
        return f"timeout failed: {type(e).__name__}: {e}"
    return f"\U0001f910 timed out <@{uid}> for {dur}" + (f" — {reason}" if reason else "")


async def _mod_untimeout(g, options: dict, payload: dict) -> str:
    if not _has_perm(payload, _PERM_MODERATE_MEMBERS):
        return "need `Moderate Members` perm."
    uid = options.get("user")
    if not uid:
        return "need a user."
    member = g.get_member(int(uid)) or await g.fetch_member(int(uid))
    reason = options.get("reason") or None
    try:
        await member.timeout(None, reason=reason)
    except Exception as e:
        return f"untimeout failed: {type(e).__name__}: {e}"
    return f"\U0001f9fc untimed-out <@{uid}>"


async def _mod_slowmode(bot, options: dict, payload: dict, channel_id) -> str:
    if not _has_perm(payload, _PERM_MANAGE_CHANNELS):
        return "need `Manage Channels` perm."
    secs = int(options.get("seconds", -1))
    if secs < 0 or secs > 21600:
        return "seconds must be 0-21600."
    chan = bot.get_channel(int(channel_id)) if channel_id else None
    if chan is None:
        return "*sniffs* this channel isn't visible to me."
    try:
        await chan.edit(slowmode_delay=secs)
    except Exception as e:
        return f"slowmode failed: {type(e).__name__}: {e}"
    return f"\U0001f422 slowmode = {secs}s" if secs else "\U0001f407 slowmode off"


async def _mod_nick(g, options: dict, payload: dict) -> str:
    if not _has_perm(payload, _PERM_MANAGE_NICKNAMES):
        return "need `Manage Nicknames` perm."
    uid = options.get("user")
    if not uid:
        return "need a user."
    nick = (options.get("nick") or "").strip() or None
    member = g.get_member(int(uid)) or await g.fetch_member(int(uid))
    try:
        await member.edit(nick=nick)
    except Exception as e:
        return f"nick change failed: {type(e).__name__}: {e}"
    return f"renamed <@{uid}> to **{nick}**" if nick else f"cleared <@{uid}>'s nick"


def create_app(bot) -> aiohttp.web.Application:
    app = aiohttp.web.Application()
    app["bot"] = bot
    app.router.add_post("/interactions", handle_interaction)
    return app
