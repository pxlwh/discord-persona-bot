"""Emoji reactions on keyword matches.

The persona owns the triggers ([[reactions]] in the TOML: a regex and an emoji).
A persona with no reactions disables this cog's behavior entirely, no code path
changes needed.
"""

import logging

import discord
from discord.ext import commands

from config import IGNORED_USERS, PERSONA

logger = logging.getLogger("bot.reactions")


class ReactionsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or message.author.id in IGNORED_USERS:
            return
        if not PERSONA.reactions:
            return

        for trigger in PERSONA.reactions:
            if trigger.pattern.search(message.content):
                try:
                    await message.add_reaction(trigger.emoji)
                except discord.HTTPException:
                    # Unknown emoji, missing permission, or rate limit. A failed
                    # decoration should never interrupt the message flow.
                    logger.debug("could not react with %s", trigger.emoji, exc_info=True)
                break  # one reaction per message, not a pile


async def setup(bot: commands.Bot):
    await bot.add_cog(ReactionsCog(bot))
