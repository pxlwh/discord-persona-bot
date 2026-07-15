"""Entry point.

Runs the gateway client and, if a public key is configured, an HTTP interactions
server alongside it. See README for why both exist.
"""

import logging

import aiohttp
import aiohttp.web
import discord
from discord.ext import commands
from openai import AsyncOpenAI

from cogs.mood import MoodState
from config import (
    DISCORD_TOKEN,
    INTERACTIONS_ENABLED,
    INTERACTIONS_HOST,
    INTERACTIONS_PORT,
    OWNER_ID,
    PERSONA,
    RECAP_ENABLED,
    VISION_BASE_URL,
    VISION_ENABLED,
    VISION_API_KEY,
    setup_logging,
)

setup_logging()
logger = logging.getLogger("bot")

intents = discord.Intents.default()
intents.messages = True
intents.message_content = True
intents.members = True

COGS = [
    "cogs.mood",
    "cogs.dice",
    "cogs.reminders",
    "cogs.stats",
    "cogs.reactions",
    "cogs.awareness",
    "cogs.chat",
    "cogs.owner",
    "cogs.mod",
    "cogs.colors",
]

# Only loaded when configured, so a minimal .env still boots.
OPTIONAL_COGS = {
    "cogs.weekly_recap": RECAP_ENABLED,
}


class PersonaBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!", intents=intents, owner_id=OWNER_ID)
        # Vision uses the OpenAI SDK; text is posted directly over this session
        # (see utils/llm.py). None when no vision provider is configured.
        self.ai_vision = (
            AsyncOpenAI(api_key=VISION_API_KEY, base_url=VISION_BASE_URL)
            if VISION_ENABLED
            else None
        )
        self.mood_state = MoodState()
        self.session: aiohttp.ClientSession | None = None
        self._http_runner: aiohttp.web.AppRunner | None = None

    async def setup_hook(self):
        self.session = aiohttp.ClientSession()

        for ext in COGS:
            await self.load_extension(ext)
            logger.info("Loaded %s", ext)

        for ext, enabled in OPTIONAL_COGS.items():
            if enabled:
                await self.load_extension(ext)
                logger.info("Loaded %s", ext)
            else:
                logger.info("Skipped %s (not configured)", ext)

        if INTERACTIONS_ENABLED:
            from http_server import create_app

            app = create_app(self)
            self._http_runner = aiohttp.web.AppRunner(app)
            await self._http_runner.setup()
            site = aiohttp.web.TCPSite(self._http_runner, INTERACTIONS_HOST, INTERACTIONS_PORT)
            await site.start()
            logger.info(
                "HTTP interactions listening on %s:%s", INTERACTIONS_HOST, INTERACTIONS_PORT
            )
        else:
            logger.info("HTTP interactions disabled (no DISCORD_PUBLIC_KEY); using gateway")

        logger.info("Persona: %s (%s)", PERSONA.name, PERSONA.default_mood)

    async def close(self):
        if self.session:
            await self.session.close()
        if self._http_runner:
            await self._http_runner.cleanup()
        await super().close()

    async def on_command_error(self, ctx, error):
        if isinstance(error, (commands.CommandNotFound, commands.NotOwner)):
            return
        logger.error("Command error: %s", error)


def main():
    PersonaBot().run(DISCORD_TOKEN, log_handler=None)


if __name__ == "__main__":
    main()
