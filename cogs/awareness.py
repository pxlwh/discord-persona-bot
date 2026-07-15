import logging

import discord
from discord.ext import commands

from utils.awareness import get_awareness, TickerEntry

logger = logging.getLogger("bot.awareness")

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp")
VIDEO_EXTS = (".mp4", ".webm", ".mov", ".avi", ".mkv")


def _classify_attachment(attachment: discord.Attachment) -> str:
    name = (attachment.filename or "").lower()
    ct = (attachment.content_type or "").lower()
    if any(name.endswith(e) for e in IMAGE_EXTS) or ct.startswith("image/"):
        return "image"
    if any(name.endswith(e) for e in VIDEO_EXTS) or ct.startswith("video/"):
        return "video"
    return "file"


class AwarenessCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot:
            return
        if not message.guild:
            return

        # Classify attachment
        attachment_type = ""
        has_attachment = bool(message.attachments)
        if has_attachment:
            attachment_type = _classify_attachment(message.attachments[0])

        # Build ticker entry
        reply_to = None
        if message.reference and message.reference.resolved:
            ref = message.reference.resolved
            if isinstance(ref, discord.Message):
                reply_to = ref.author.display_name

        content = message.content or ""
        if not content and has_attachment:
            content = f"[shared {attachment_type or 'file'}]"

        entry = TickerEntry(
            author_name=message.author.display_name,
            author_id=message.author.id,
            content=content[:300],
            timestamp=message.created_at.timestamp(),
            has_attachment=has_attachment,
            attachment_type=attachment_type,
            reply_to=reply_to,
        )

        ca = get_awareness(message.channel.id)
        ca.observe(entry)

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent):
        if not payload.guild_id:
            return

        ca = get_awareness(payload.channel_id)

        # Try to find the message content from ticker
        channel = self.bot.get_channel(payload.channel_id)
        if not channel:
            return

        try:
            message = await channel.fetch_message(payload.message_id)
            if message.author.bot:
                return
            total_reactions = sum(r.count for r in message.reactions)
            ca.add_reaction_highlight(
                message_id=payload.message_id,
                author_name=message.author.display_name,
                content=message.content or "[attachment]",
                reaction_count=total_reactions,
                timestamp=message.created_at.timestamp(),
            )
        except Exception:
            pass


async def setup(bot: commands.Bot):
    await bot.add_cog(AwarenessCog(bot))
