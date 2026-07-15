"""Mood: a slow drift the persona defines, plus a patience mechanic.

Two ideas worth stealing:

* Moods drift on a clock rather than per message, so the bot reads as having a
  state of its own instead of rerolling a personality every reply.
* Ping fatigue: spam it and it goes terse. A bot that never tires reads as a
  vending machine.

Both are persona-defined; this cog only runs the machinery.
"""

import logging
import random
import time
from datetime import UTC, datetime

import discord
from discord import app_commands
from discord.ext import commands

from config import (
    FATIGUE_PINGS,
    FATIGUE_WINDOW,
    MOOD_MAX_SECONDS,
    MOOD_MIN_SECONDS,
    PERSONA,
)

logger = logging.getLogger("bot.mood")


class MoodState:
    """Shared mood, attached to the bot instance."""

    def __init__(self):
        self.current = PERSONA.default_mood
        self.next_change = 0.0
        self.ping_count = 0
        self.ping_window = 0.0

    def get_mood(self) -> str:
        now = time.time()

        # Patience: too many pings inside the window and it withdraws.
        if now - self.ping_window > FATIGUE_WINDOW:
            self.ping_count = 0
            self.ping_window = now
        self.ping_count += 1
        if self.ping_count > FATIGUE_PINGS:
            return PERSONA.fatigue_mood

        if now >= self.next_change:
            pool = PERSONA.mood_pool(datetime.now(UTC).hour)
            self.current = random.choice(pool)
            self.next_change = now + random.uniform(MOOD_MIN_SECONDS, MOOD_MAX_SECONDS)

        return self.current


class MoodCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="mood", description="Check the bot's current mood")
    async def cmd_mood(self, interaction: discord.Interaction):
        await interaction.response.defer()
        mood = self.bot.mood_state.current or PERSONA.default_mood
        await interaction.followup.send(
            PERSONA.reply("mood_report", name=PERSONA.name, mood=mood)
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(MoodCog(bot))
