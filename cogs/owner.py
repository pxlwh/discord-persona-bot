import logging

import discord
from discord.ext import commands

logger = logging.getLogger("bot.owner")


class OwnerCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._synced = False

    async def _sync_guilds(self) -> list[tuple[str, list[str]]]:
        results = []
        for guild in self.bot.guilds:
            try:
                self.bot.tree.copy_global_to(guild=guild)
                cmds = await self.bot.tree.sync(guild=guild)
                results.append((guild.name, [c.name for c in cmds]))
            except Exception as e:
                results.append((guild.name, [f"FAILED: {e}"]))
                logger.error(f"Sync failed for {guild.name}: {e}")
        return results

    @commands.Cog.listener()
    async def on_ready(self):
        logger.info(
            f"Logged in as {self.bot.user} (ID: {self.bot.user.id}), "
            f"guilds: {[g.name for g in self.bot.guilds]}"
        )
        await self.bot.change_presence(activity=discord.CustomActivity(name="\U0001f343"))
        if not self._synced:
            results = await self._sync_guilds()
            for name, cmds in results:
                logger.info(f"Guild sync {name}: {cmds}")
            self._synced = True

            reminders_cog = self.bot.get_cog("RemindersCog")
            if reminders_cog:
                reminders_cog.restore_reminders()
        else:
            logger.info("Reconnected, skipping sync")

    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild):
        try:
            self.bot.tree.copy_global_to(guild=guild)
            cmds = await self.bot.tree.sync(guild=guild)
            logger.info(f"Synced to new guild {guild.name}: {[c.name for c in cmds]}")
        except Exception as e:
            logger.error(f"Failed to sync to new guild {guild.name}: {e}")

    @commands.command(name="sync")
    @commands.is_owner()
    async def cmd_sync(self, ctx: commands.Context):
        """Force re-sync slash commands to all guilds."""
        results = await self._sync_guilds()
        lines = [f"{name}: {cmds}" for name, cmds in results]
        await ctx.reply("\n".join(lines), mention_author=False)


async def setup(bot: commands.Bot):
    await bot.add_cog(OwnerCog(bot))
