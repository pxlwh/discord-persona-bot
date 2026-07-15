"""Color-role panels (Color-Chan replacement) — image-rendered labels.

Owner prefix cmds:
  !colorimport               — scan current guild's roles, match palette names → DB
  !colorbootstrap            — create any missing palette roles in this guild w/ hex
  !colorpost                 — post 5 image panels w/ button rows in current channel
  !colorexport               — dump the guild's color→role mapping as JSON
  !colorrestore <json>       — restore a previously exported JSON dump

User clicks a numbered button → bot strips other palette roles in this
guild and assigns the picked one. Click same one again to remove.
"""

from __future__ import annotations

import io
import os
import logging

import discord
from discord.ext import commands
from PIL import Image, ImageDraw, ImageFont

from utils import colors_db
from utils.colors_palette import PALETTE

logger = logging.getLogger("bot.colors")

# Font path varies by distro, so try the common ones and fall back to PIL's
# built-in rather than crashing. Override with COLOR_FONT_PATH if yours is
# elsewhere or you just want a different face.
_FONT_CANDIDATES = (
    os.getenv("COLOR_FONT_PATH", ""),
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",  # debian, ubuntu
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",              # arch
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",           # fedora
    "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans-Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",      # macos
)
_FONT_SIZE = 26
_BG = (0, 0, 0, 0)  # transparent
_COL_PAD = 30
_ROW_H = 42
_LEFT_PAD = 16
_TOP_PAD = 12


def _load_font() -> ImageFont.ImageFont:
    """First font that exists wins. PIL's default is ugly but it renders."""
    for path in _FONT_CANDIDATES:
        if path and os.path.isfile(path):
            try:
                return ImageFont.truetype(path, _FONT_SIZE)
            except OSError:
                continue
    logger.warning(
        "no DejaVu-style font found; falling back to PIL default. "
        "Set COLOR_FONT_PATH to a .ttf for readable swatch labels."
    )
    return ImageFont.load_default()


def _hex_to_rgb(hx: str) -> tuple[int, int, int]:
    h = hx.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _resolve(guild_id: str, idx: int) -> tuple[str, str]:
    row = colors_db.get(guild_id, idx)
    if row:
        return (row.get("name") or PALETTE[idx - 1][0],
                row.get("hex")  or PALETTE[idx - 1][1])
    return PALETTE[idx - 1]


def _build_image(guild_id: str, start_idx: int, end_idx: int) -> discord.File:
    """Render a PNG with two columns of 5 colored labels."""
    half = (end_idx - start_idx + 1) // 2
    font = _load_font()

    # measure max left-column width for alignment
    max_left_w = 0
    entries = []
    for r in range(half):
        l_idx = start_idx + r
        r_idx = start_idx + half + r
        l_name, l_hex = _resolve(guild_id, l_idx)
        rt_name, rt_hex = _resolve(guild_id, r_idx)
        l_text = f"{l_idx:>2}. {l_name}"
        r_text = f"{r_idx:>2}. {rt_name}"
        entries.append((l_text, l_hex, r_text, rt_hex))
        bbox = font.getbbox(l_text)
        max_left_w = max(max_left_w, bbox[2] - bbox[0])

    col2_x = _LEFT_PAD + max_left_w + _COL_PAD
    # determine canvas width from widest right-col text
    max_right_w = 0
    for _, _, r_text, _ in entries:
        bbox = font.getbbox(r_text)
        max_right_w = max(max_right_w, bbox[2] - bbox[0])
    width = col2_x + max_right_w + _LEFT_PAD
    height = _TOP_PAD * 2 + half * _ROW_H

    img = Image.new("RGBA", (width, height), _BG)
    draw = ImageDraw.Draw(img)

    for i, (l_text, l_hex, r_text, r_hex) in enumerate(entries):
        y = _TOP_PAD + i * _ROW_H
        draw.text((_LEFT_PAD, y), l_text, font=font, fill=_hex_to_rgb(l_hex))
        draw.text((col2_x,    y), r_text, font=font, fill=_hex_to_rgb(r_hex))

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    buf.seek(0)
    return discord.File(buf, filename=f"colors_{start_idx}_{end_idx}.png")


def _build_view(start_idx: int, end_idx: int) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    for n in range(start_idx, end_idx + 1):
        view.add_item(
            discord.ui.Button(
                style=discord.ButtonStyle.primary,
                label=str(n),
                custom_id=f"color_{n}",
            )
        )
    return view


_PANELS = [(1, 10), (11, 20), (21, 30), (31, 40), (41, 50)]


class ColorsCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        colors_db.init()

    @commands.command(name="colorimport")
    @commands.is_owner()
    async def colorimport(self, ctx):
        if not ctx.guild:
            await ctx.send("guild only.")
            return
        roles_by_lower = {r.name.strip().lower(): r for r in ctx.guild.roles}
        matched = 0
        for i, (name, default_hx) in enumerate(PALETTE, start=1):
            r = roles_by_lower.get(name.lower())
            if r:
                actual_hex = f"#{r.colour.value:06x}" if r.colour.value else default_hx
                colors_db.upsert(str(ctx.guild.id), i, name, actual_hex, str(r.id))
                matched += 1
            else:
                colors_db.upsert(str(ctx.guild.id), i, name, default_hx, None)
        await ctx.send(f"imported {matched}/50 matched roles for **{ctx.guild.name}** (live hex).")

    @commands.command(name="colorbootstrap")
    @commands.is_owner()
    async def colorbootstrap(self, ctx):
        if not ctx.guild:
            await ctx.send("guild only.")
            return
        roles_by_lower = {r.name.strip().lower(): r for r in ctx.guild.roles}
        created = 0
        for i, (name, hx) in enumerate(PALETTE, start=1):
            existing = roles_by_lower.get(name.lower())
            if existing is None:
                try:
                    r = await ctx.guild.create_role(
                        name=name,
                        color=discord.Color(int(hx.lstrip("#"), 16)),
                        reason="color role bootstrap",
                    )
                    colors_db.upsert(str(ctx.guild.id), i, name, hx, str(r.id))
                    created += 1
                except Exception as e:
                    await ctx.send(f"create `{name}` failed: {type(e).__name__}: {e}")
                    return
            else:
                actual_hex = f"#{existing.colour.value:06x}" if existing.colour.value else hx
                colors_db.upsert(str(ctx.guild.id), i, name, actual_hex, str(existing.id))
        await ctx.send(f"bootstrap complete — created {created} role(s).")

    @commands.command(name="colorpost")
    @commands.is_owner()
    async def colorpost(self, ctx):
        if not ctx.guild:
            await ctx.send("guild only.")
            return
        for start, end in _PANELS:
            f = _build_image(str(ctx.guild.id), start, end)
            await ctx.channel.send(file=f, view=_build_view(start, end))
        try:
            await ctx.message.delete()
        except Exception:
            pass

    @commands.command(name="colorexport")
    @commands.is_owner()
    async def colorexport(self, ctx):
        if not ctx.guild:
            await ctx.send("guild only.")
            return
        payload = colors_db.export_json(str(ctx.guild.id))
        for i in range(0, len(payload), 1900):
            await ctx.send(f"```json\n{payload[i:i+1900]}\n```")

    @commands.command(name="colorrestore")
    @commands.is_owner()
    async def colorrestore(self, ctx, *, payload: str):
        if not ctx.guild:
            await ctx.send("guild only.")
            return
        payload = payload.strip()
        if payload.startswith("```"):
            payload = "\n".join(payload.splitlines()[1:-1])
        try:
            n = colors_db.import_json(str(ctx.guild.id), payload)
        except Exception as e:
            await ctx.send(f"restore failed: {type(e).__name__}: {e}")
            return
        await ctx.send(f"restored {n} entries for **{ctx.guild.name}**.")


async def setup(bot):
    await bot.add_cog(ColorsCog(bot))
