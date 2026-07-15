import logging

import discord
from discord import app_commands
from discord.ext import commands

from utils.history import clear_user_history

from config import PERSONA

logger = logging.getLogger("bot.stats")


class StatsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="stats", description="Show server stats")
    async def cmd_stats(self, interaction: discord.Interaction):
        await interaction.response.defer()
        g = interaction.guild
        if g is None:
            await interaction.followup.send(PERSONA.reply("guild_only"))
            return
        total = g.member_count or 0
        text_ch = sum(1 for c in g.channels if isinstance(c, discord.TextChannel))
        voice_ch = sum(1 for c in g.channels if isinstance(c, discord.VoiceChannel))
        roles = len(g.roles) - 1
        boosts = g.premium_subscription_count or 0
        tier = g.premium_tier

        embed = discord.Embed(title=f"\U0001f4ca {g.name}", color=0x00FF00)
        embed.add_field(name="Members", value=str(total), inline=True)
        embed.add_field(name="Channels", value=f"{text_ch} text \u00b7 {voice_ch} voice", inline=True)
        embed.add_field(name="Roles", value=str(roles), inline=True)
        embed.add_field(name="Boosts", value=f"{boosts} (tier {tier})", inline=True)
        embed.add_field(name="Created", value=f"<t:{int(g.created_at.timestamp())}:R>", inline=True)
        embed.set_footer(text=PERSONA.reply("stats_footer"))
        await interaction.followup.send(embed=embed)

    @app_commands.command(name="forget", description="Clear your conversation history")
    async def cmd_forget(self, interaction: discord.Interaction):
        await interaction.response.defer()
        clear_user_history(interaction.user.id)
        await interaction.followup.send(PERSONA.reply("forget"))


async def setup(bot: commands.Bot):
    await bot.add_cog(StatsCog(bot))
