"""Weekly channel recap.

Once a week, reads the recent history of a source channel (including image
attachments, if a vision provider is configured) and posts an in-character
comment about it to a destination channel. Manual one-shot via `!recap`
(owner only).

Disabled unless RECAP_SOURCE_CHANNEL_ID and RECAP_DEST_CHANNEL_ID are both set.
"""

from __future__ import annotations

import logging
from datetime import datetime, time, timezone

import discord
from discord.ext import commands, tasks

from config import (
    IGNORED_USERS,
    MAX_RESPONSE_TOKENS,
    PERSONA,
    RECAP_DEPTH,
    RECAP_DEST_CHANNEL_ID,
    RECAP_HOUR_UTC,
    RECAP_SOURCE_CHANNEL_ID,
    RECAP_WEEKDAY,
    VISION_ENABLED,
)
from utils.llm import complete_vision, query_text

logger = logging.getLogger("bot.recap")

# A daily loop gated on the weekday survives restarts better than hours=168,
# which restarts its countdown from zero every time the process comes back.
RECAP_TIME = time(hour=RECAP_HOUR_UTC, minute=0, tzinfo=timezone.utc)

MAX_IMAGES_PER_MESSAGE = 2
DISCORD_CHUNK = 1900


class WeeklyRecapCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.weekly_task.start()

    def cog_unload(self):
        self.weekly_task.cancel()

    @tasks.loop(time=RECAP_TIME)
    async def weekly_task(self):
        if datetime.now(timezone.utc).weekday() != RECAP_WEEKDAY:
            return
        await self.run_recap()

    @weekly_task.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()

    @commands.command(name="recap")
    @commands.is_owner()
    async def recap_cmd(self, ctx):
        """One-shot trigger."""
        await ctx.send(PERSONA.reply("recap_running"))
        try:
            await self.run_recap()
        except Exception as e:
            logger.exception("manual recap failed")
            await ctx.send(PERSONA.reply("recap_failed", error=f"{type(e).__name__}: {e}"))

    async def _resolve(self, channel_id: int):
        return self.bot.get_channel(channel_id) or await self.bot.fetch_channel(channel_id)

    async def run_recap(self):
        src = await self._resolve(RECAP_SOURCE_CHANNEL_ID)
        dst = await self._resolve(RECAP_DEST_CHANNEL_ID)

        # Same author gate as chat/reactions: ignored users never reach the model.
        # Read deeper than RECAP_DEPTH so filtering doesn't thin out the recap.
        msgs = []
        async for m in src.history(limit=RECAP_DEPTH * 2):
            if m.author.bot or m.author.id in IGNORED_USERS:
                continue
            msgs.append(m)
            if len(msgs) >= RECAP_DEPTH:
                break
        msgs.reverse()  # oldest -> newest

        parts: list[dict] = [{"type": "text", "text": PERSONA.recap_prompt}]
        for m in msgs:
            stamp = m.created_at.astimezone(timezone.utc).strftime("%m-%d %H:%M")
            text = (m.content or "").strip()
            if text:
                parts.append(
                    {"type": "text", "text": f"[{stamp}] {m.author.display_name}: {text}"}
                )
            if VISION_ENABLED:
                for att in m.attachments[:MAX_IMAGES_PER_MESSAGE]:
                    if (att.content_type or "").lower().startswith("image/"):
                        parts.append({"type": "image_url", "image_url": {"url": att.url}})

        if len(parts) == 1:
            await dst.send(PERSONA.reply("recap_empty"))
            return

        try:
            if VISION_ENABLED:
                # The recap writes its own prompt as the first part, so this goes
                # through the raw vision call rather than the persona-wrapped one.
                text = await complete_vision(
                    self.bot.session,
                    [{"role": "user", "content": parts}],
                    system=None,
                    max_tokens=MAX_RESPONSE_TOKENS,
                )
            else:
                # No vision provider: flatten to text and use the text model. The
                # recap is mostly reading chat anyway; images are a bonus.
                blob = "\n".join(p["text"] for p in parts if p.get("type") == "text")
                text = await query_text(
                    self.bot.session,
                    [{"role": "user", "content": blob}],
                    is_simple=False,
                    mood_state=self.bot.mood_state,
                )
        except Exception as e:
            logger.exception("recap model call failed")
            await dst.send(PERSONA.reply("recap_failed", error=f"{type(e).__name__}: {e}"))
            return

        if not text:
            await dst.send(PERSONA.reply("recap_empty"))
            return

        logger.info("recap posted to %s (%d messages read)", RECAP_DEST_CHANNEL_ID, len(msgs))
        for i in range(0, len(text), DISCORD_CHUNK):
            await dst.send(text[i : i + DISCORD_CHUNK])


async def setup(bot):
    await bot.add_cog(WeeklyRecapCog(bot))
