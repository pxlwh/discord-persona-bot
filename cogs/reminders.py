import re
import json
import time
import asyncio
import logging

import discord
from discord import app_commands
from discord.ext import commands

from config import PERSONA, REMINDERS_FILE

logger = logging.getLogger("bot.reminders")


def humanize_duration(secs: int) -> str:
    """900 -> '15m'. Shared by the chat, slash, and HTTP paths."""
    h, m = divmod(secs // 60, 60)
    d, h = divmod(h, 24)
    parts = [f"{d}d" if d else "", f"{h}h" if h else "", f"{m}m" if m else ""]
    return " ".join(p for p in parts if p) or f"{secs}s"


def parse_duration(s: str) -> int | None:
    pattern = re.compile(r"(?:(\d+)\s*d)?(?:(\d+)\s*h)?(?:(\d+)\s*m)?(?:(\d+)\s*s)?", re.I)
    m = pattern.fullmatch(s.strip())
    if not m or not any(m.groups()):
        return None
    d, h, mn, sc = (int(x or 0) for x in m.groups())
    total = d * 86400 + h * 3600 + mn * 60 + sc
    return total if total > 0 else None


def load_reminders() -> list:
    if REMINDERS_FILE.exists():
        try:
            return json.loads(REMINDERS_FILE.read_text(encoding="utf-8"))
        except Exception:
            return []
    return []


def save_reminders(reminders: list):
    try:
        REMINDERS_FILE.write_text(json.dumps(reminders, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        logger.error(f"save_reminders: {e}")


class RemindersCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._tasks: set[asyncio.Task] = set()

    def cog_unload(self):
        for task in self._tasks:
            task.cancel()
        self._tasks.clear()

    def _schedule(self, uid: int, channel_id: int | None, text: str, delay: float):
        task = asyncio.create_task(self._fire(uid, channel_id, text, delay))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _fire(self, uid: int, channel_id: int | None, text: str, delay: float):
        await asyncio.sleep(delay)
        try:
            ch = self.bot.get_channel(channel_id) if channel_id else None
            if ch:
                await ch.send(f"<@{uid}> \u23f0 Reminder: **{text}**")
            else:
                user = await self.bot.fetch_user(uid)
                await user.send(f"\u23f0 Reminder: **{text}**")
        except Exception as e:
            logger.error(f"fire_reminder failed: {e}")
        reminders = [
            r for r in load_reminders()
            if not (r["uid"] == uid and r["text"] == text)
        ]
        save_reminders(reminders)

    def add_reminder(self, uid: int, channel_id: int | None, text: str, seconds: int):
        due = time.time() + seconds
        reminders = load_reminders()
        reminders.append({"uid": uid, "channel_id": channel_id, "text": text, "due": due})
        save_reminders(reminders)
        self._schedule(uid, channel_id, text, float(seconds))

    def restore_reminders(self):
        now = time.time()
        reminders = load_reminders()
        kept = []
        for r in reminders:
            if r["due"] <= now:
                self._schedule(r["uid"], r.get("channel_id"), r["text"], 0)
            else:
                self._schedule(r["uid"], r.get("channel_id"), r["text"], r["due"] - now)
                kept.append(r)
        save_reminders(kept)
        if reminders:
            logger.info(f"Restored {len(reminders)} reminders ({len(kept)} pending, {len(reminders) - len(kept)} immediate)")

    @app_commands.command(name="remind", description="Set a reminder")
    @app_commands.describe(
        when="How long until the reminder (e.g. 30s, 2h, 30m, 1d2h30m)",
        reminder="What to remind you about",
    )
    async def cmd_remind(self, interaction: discord.Interaction, when: str, reminder: str):
        await interaction.response.defer()
        secs = parse_duration(when)
        if secs is None:
            await interaction.followup.send(
                "I couldn't parse that time. Try something like `2h`, `30m`, or `1d2h30m`."
            )
            return
        self.add_reminder(interaction.user.id, interaction.channel_id, reminder, secs)
        await interaction.followup.send(
            PERSONA.reply("reminder_set", text=reminder, human=humanize_duration(secs))
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(RemindersCog(bot))
