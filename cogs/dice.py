import re
import random
import logging

import discord
from discord import app_commands
from discord.ext import commands

from config import PERSONA

logger = logging.getLogger("bot.dice")

DICE_RE = re.compile(r"(\d*)d(%|\d+)", re.I)
MOD_RE = re.compile(r"([+-]\d+)\s*$")


def roll_dice(expr: str) -> str | None:
    expr = expr.strip()
    if expr.lower() in ("coin", "flip"):
        return f"\U0001f4b0 **{random.choice(['heads', 'tails'])}**"

    groups = DICE_RE.findall(expr)
    if not groups:
        return None

    all_rolls = []
    labels = []
    for count_s, sides_s in groups:
        n = int(count_s) if count_s else 1
        sides = 100 if sides_s == "%" else int(sides_s)
        if n < 1 or n > 100 or sides < 1 or sides > 1000000:
            return "those dice don't exist in any known reality"
        rolls = [random.randint(1, sides) for _ in range(n)]
        all_rolls.extend(rolls)
        labels.append(f"{n}d{sides}")

    mod_m = MOD_RE.search(expr)
    mod = int(mod_m.group(1)) if mod_m else 0
    total = sum(all_rolls) + mod

    label = " + ".join(labels)
    if mod:
        label += f"{'+' if mod > 0 else ''}{mod}"
    roll_str = ", ".join(str(r) for r in all_rolls)
    if len(all_rolls) == 1 and not mod:
        return f"\U0001f3b2 `{label}` \u2192 **{total}**"
    mod_str = f" {'+' if mod >= 0 else ''}{mod}" if mod else ""
    return f"\U0001f3b2 `{label}` \u2192 [{roll_str}]{mod_str} = **{total}**"


class DiceCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="roll", description="Roll dice -- d20, 2d6+1d4+3, d%, coin")
    @app_commands.describe(dice="Dice expression (e.g. d20, 2d6+5, 3d8+1d4, d%, coin)")
    async def cmd_roll(self, interaction: discord.Interaction, dice: str):
        await interaction.response.defer()
        result = roll_dice(dice)
        if result is None:
            await interaction.followup.send(
                PERSONA.reply("dice_invalid")
            )
        else:
            await interaction.followup.send(result)


async def setup(bot: commands.Bot):
    await bot.add_cog(DiceCog(bot))
