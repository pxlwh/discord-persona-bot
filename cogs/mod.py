"""Moderation cog — `/mod` slash command group.

Schemas live here so the gateway tree publishes them. Execution runs
through `http_server._run_mod`; cog method bodies are dead at runtime.

Permission model: the *invoker's* Discord guild permissions decide.
Each subcommand asks for the relevant flag (Kick Members, Ban Members,
Manage Messages, Moderate Members, Manage Channels, Manage Nicknames).
"""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands


_HANDLED_VIA_HTTP = "*handled via interactions endpoint*"


class ModCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    mod = app_commands.Group(name="mod", description="Moderation commands")

    @mod.command(name="purge", description="Delete the last N messages in this channel")
    @app_commands.describe(count="How many messages (1-100)", user="Only delete messages by this user")
    async def purge(self, interaction: discord.Interaction, count: int,
                    user: discord.User | None = None):
        await interaction.response.send_message(_HANDLED_VIA_HTTP, ephemeral=True)

    @mod.command(name="kick", description="Kick a member")
    @app_commands.describe(user="Member to kick", reason="Audit-log reason")
    async def kick(self, interaction: discord.Interaction, user: discord.Member,
                   reason: str | None = None):
        await interaction.response.send_message(_HANDLED_VIA_HTTP, ephemeral=True)

    @mod.command(name="ban", description="Ban a member")
    @app_commands.describe(
        user="User to ban (id or @mention)",
        reason="Audit-log reason",
        delete_days="Delete messages from the last N days (0-7)",
    )
    async def ban(self, interaction: discord.Interaction, user: discord.User,
                  reason: str | None = None, delete_days: int = 0):
        await interaction.response.send_message(_HANDLED_VIA_HTTP, ephemeral=True)

    @mod.command(name="unban", description="Unban a user by id")
    @app_commands.describe(user_id="User id", reason="Audit-log reason")
    async def unban(self, interaction: discord.Interaction, user_id: str,
                    reason: str | None = None):
        await interaction.response.send_message(_HANDLED_VIA_HTTP, ephemeral=True)

    @mod.command(name="timeout", description="Timeout a member (e.g. 30m, 2h, 1d)")
    @app_commands.describe(user="Member", duration="e.g. 30m, 2h, 1d (max 28d)", reason="Audit-log reason")
    async def timeout(self, interaction: discord.Interaction, user: discord.Member,
                      duration: str, reason: str | None = None):
        await interaction.response.send_message(_HANDLED_VIA_HTTP, ephemeral=True)

    @mod.command(name="untimeout", description="Remove a member's timeout")
    @app_commands.describe(user="Member", reason="Audit-log reason")
    async def untimeout(self, interaction: discord.Interaction, user: discord.Member,
                        reason: str | None = None):
        await interaction.response.send_message(_HANDLED_VIA_HTTP, ephemeral=True)

    @mod.command(name="slowmode", description="Set slowmode in this channel (seconds, 0=off)")
    @app_commands.describe(seconds="0 to disable, max 21600 (6h)")
    async def slowmode(self, interaction: discord.Interaction, seconds: int):
        await interaction.response.send_message(_HANDLED_VIA_HTTP, ephemeral=True)

    @mod.command(name="nick", description="Change a member's nickname (empty to reset)")
    @app_commands.describe(user="Member", nick="New nickname (omit to clear)")
    async def nick(self, interaction: discord.Interaction, user: discord.Member,
                   nick: str | None = None):
        await interaction.response.send_message(_HANDLED_VIA_HTTP, ephemeral=True)


async def setup(bot):
    await bot.add_cog(ModCog(bot))
