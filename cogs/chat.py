"""Conversation: the path a normal message takes to become a reply.

Wakes on a mention, a reply to one of its own messages, or a persona wake word.
Everything it says here comes from the persona's [replies] table, so this file
has no voice of its own.
"""

import logging
import re

import discord
from discord.ext import commands
from openai import OpenAIError

from cogs.dice import roll_dice
from cogs.reminders import humanize_duration, parse_duration
from config import (
    DISCORD_MAX_CHARS,
    IGNORED_USERS,
    MAX_HISTORY_CHARS,
    PERSONA,
    VISION_ENABLED,
)
from utils.awareness import build_awareness_context
from utils.history import (
    clear_user_history,
    conversation_history,
    get_history,
    save_user_history,
    truncate_history,
)
from utils.llm import (
    extract_text_from_pdf,
    is_image_request,
    is_simple_question,
    query_text,
    query_vision,
)

logger = logging.getLogger("bot.chat")

REMIND_RE = re.compile(
    r"remind\s+(?:me\s+)?(?:in\s+)?(\d+[dhms][\d\s\w]*?)\s+(?:to\s+)?(.+)", re.I
)

FORGET_PHRASES = ("forget", "forget me", "clear history", "reset")
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".webp")
MAX_IMAGES_PER_TURN = 3


class ChatCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def _should_answer(self, message: discord.Message, content: str) -> tuple[bool, str]:
        """Mention, reply-to-us, or a persona wake word."""
        mention = f"<@{self.bot.user.id}>"
        if content.startswith(mention):
            return True, content.replace(mention, "").strip()

        ref = message.reference
        if (
            ref
            and isinstance(ref.resolved, discord.Message)
            and ref.resolved.author == self.bot.user
        ):
            return True, content

        if PERSONA.wake_pattern and PERSONA.wake_pattern.search(content):
            return True, content

        return False, content

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or message.author.id in IGNORED_USERS:
            return

        should_answer, content = self._should_answer(message, message.content.strip())
        if not should_answer:
            return

        uid = message.author.id

        if content.lower() in FORGET_PHRASES:
            clear_user_history(uid)
            await message.reply(PERSONA.reply("forget"), mention_author=False)
            return

        if re.search(r"\d+d\d+", content, re.I):
            result = roll_dice(content)
            if result:
                await message.reply(result, mention_author=False)
                return

        remind_match = REMIND_RE.search(content)
        if remind_match:
            seconds = parse_duration(remind_match.group(1))
            text = remind_match.group(2).strip()
            if seconds and text:
                reminders = self.bot.get_cog("RemindersCog")
                if reminders:
                    reminders.add_reminder(uid, message.channel.id, text, seconds)
                    await message.reply(
                        PERSONA.reply(
                            "reminder_set", text=text, human=humanize_duration(seconds)
                        ),
                        mention_author=False,
                    )
                    return

        image_urls: list[str] = []
        for attachment in message.attachments:
            name = (attachment.filename or "").lower()
            content_type = (attachment.content_type or "").lower()
            if name.endswith(IMAGE_EXTS) or content_type.startswith("image/"):
                image_urls.append(attachment.url)
            elif name.endswith(".pdf"):
                try:
                    content = extract_text_from_pdf(await attachment.read())
                    break
                except Exception as e:
                    await message.reply(f"[PDF Error] {e}", mention_author=False)
                    return

        if image_urls and not VISION_ENABLED:
            # No vision provider configured: say so rather than 500 on an image.
            image_urls = []
            if not content:
                await message.reply(
                    PERSONA.reply("image_unsupported"), mention_author=False
                )
                return

        if not content and not image_urls:
            return

        async with message.channel.typing():
            channel_context = build_awareness_context(message.channel.id)

            if is_image_request(content):
                reply = PERSONA.reply("image_unsupported")
                await message.reply(reply, mention_author=False)
                hist = get_history(uid)
                hist.extend(
                    [
                        {"role": "user", "content": content},
                        {"role": "assistant", "content": reply},
                    ]
                )
                conversation_history[uid] = save_user_history(uid, hist)
                return

            hist = get_history(uid)

            # Images ride along to the API but never into stored history: their
            # URLs expire, so a replayed history would 404 on the next turn.
            api_message = None
            if image_urls:
                parts: list[dict] = [{"type": "text", "text": content or "what do you see?"}]
                for url in image_urls[:MAX_IMAGES_PER_TURN]:
                    parts.append({"type": "image_url", "image_url": {"url": url}})
                api_message = {"role": "user", "content": parts}
                hist.append({"role": "user", "content": content or "(sent an image)"})
            else:
                hist.append({"role": "user", "content": content})

            if sum(len(str(m["content"])) for m in hist) > MAX_HISTORY_CHARS:
                hist = truncate_history(hist)

            try:
                if api_message:
                    response = await query_vision(
                        self.bot.ai_vision,
                        hist[:-1] + [api_message],
                        is_simple_question(content),
                        self.bot.mood_state,
                        channel_context,
                    )
                else:
                    response = await query_text(
                        self.bot.session,
                        hist,
                        is_simple_question(content),
                        self.bot.mood_state,
                        channel_context,
                    )
                hist.append({"role": "assistant", "content": response})
                conversation_history[uid] = save_user_history(uid, hist)
                await message.reply(response[:DISCORD_MAX_CHARS], mention_author=False)
            except OpenAIError as e:
                await message.reply(f"[LLM Error] {e}", mention_author=False)
            except Exception as e:
                logger.error("on_message failed: %s", e, exc_info=True)
                await message.reply(f"[Error] {e}", mention_author=False)


async def setup(bot: commands.Bot):
    await bot.add_cog(ChatCog(bot))
