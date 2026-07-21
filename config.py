"""Environment and runtime configuration.

Deployment settings only. Nothing about the bot's personality lives here, that's
in the persona TOML (see persona.py and personas/). The split is deliberate: this
file changes when you move the bot, the persona file changes when you change who
the bot is.
"""

import logging
import os
from pathlib import Path

from dotenv import load_dotenv

from persona import load_persona

load_dotenv()

# ── Discord ────────────────────────────────────────────────────────────────
DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
DISCORD_PUBLIC_KEY = os.getenv("DISCORD_PUBLIC_KEY", "")
OWNER_ID = int(os.getenv("OWNER_ID", "0"))

# Users the bot ignores completely: no chat, no reactions, excluded from recaps.
# Comma-separated ids, e.g. IGNORED_USERS=123456789,987654321
IGNORED_USERS = {
    int(uid) for uid in os.getenv("IGNORED_USERS", "").replace(" ", "").split(",") if uid
}

# ── Persona ────────────────────────────────────────────────────────────────
PERSONA_FILE = os.getenv(
    "PERSONA_FILE", str(Path(__file__).parent / "personas" / "default.toml")
)
PERSONA = load_persona(PERSONA_FILE)

# ── LLM providers ──────────────────────────────────────────────────────────
# Text and vision are configured independently, and each speaks one of two API
# dialects: Anthropic's /v1/messages or OpenAI's /chat/completions. Point either
# side at anything that speaks either dialect; you are not married to a vendor.
TEXT_API_KEY = os.getenv("TEXT_API_KEY")
TEXT_BASE_URL = os.getenv("TEXT_BASE_URL", "https://api.z.ai/api/anthropic")
MODEL_TEXT = os.getenv("MODEL_TEXT", "glm-5-turbo")

VISION_API_KEY = os.getenv("VISION_API_KEY")
VISION_BASE_URL = os.getenv("VISION_BASE_URL", "https://openrouter.ai/api/v1")
MODEL_VISION = os.getenv("MODEL_VISION", "qwen/qwen2.5-vl-72b-instruct")

API_FORMATS = ("anthropic", "openai")


def _resolve_format(var: str, base_url: str) -> str:
    """Which dialect an endpoint speaks: anthropic, openai, or auto (default).

    The auto guess is a URL sniff, which covers the common providers but is only
    a guess: a proxy at llm.internal/v1 could be either. Setting the variable
    explicitly always wins over the guess.
    """
    choice = os.getenv(var, "auto").strip().lower()
    if choice in API_FORMATS:
        return choice
    if choice != "auto":
        raise ValueError(f"{var} must be one of: auto, {', '.join(API_FORMATS)}")
    return "anthropic" if "anthropic" in (base_url or "").lower() else "openai"


TEXT_FORMAT = _resolve_format("TEXT_FORMAT", TEXT_BASE_URL)
VISION_FORMAT = _resolve_format("VISION_FORMAT", VISION_BASE_URL)

# Vision is optional. Without a key, image messages get a polite decline instead
# of a crash, and the recap skips image attachments.
VISION_ENABLED = bool(VISION_API_KEY)

if not DISCORD_TOKEN:
    raise ValueError("Missing DISCORD_TOKEN. Copy .env.example to .env and fill it in.")
if not TEXT_API_KEY:
    raise ValueError("Missing TEXT_API_KEY. Copy .env.example to .env and fill it in.")

# ── Limits ─────────────────────────────────────────────────────────────────
MAX_RESPONSE_TOKENS = int(os.getenv("MAX_RESPONSE_TOKENS", "2000"))
SIMPLE_RESPONSE_TOKENS = int(os.getenv("SIMPLE_RESPONSE_TOKENS", "500"))
DISCORD_MAX_CHARS = 1800
MAX_HISTORY_CHARS = int(os.getenv("MAX_HISTORY_CHARS", "100000"))

# ── Mood ───────────────────────────────────────────────────────────────────
# More than FATIGUE_PINGS messages inside FATIGUE_WINDOW seconds and the bot
# drops to the persona's fatigue_mood. Cheap way to make it read as a thing with
# patience rather than a vending machine.
FATIGUE_PINGS = int(os.getenv("FATIGUE_PINGS", "10"))
FATIGUE_WINDOW = int(os.getenv("FATIGUE_WINDOW", "300"))
MOOD_MIN_SECONDS = int(os.getenv("MOOD_MIN_SECONDS", "3600"))
MOOD_MAX_SECONDS = int(os.getenv("MOOD_MAX_SECONDS", "7200"))

# ── Awareness ──────────────────────────────────────────────────────────────
# The bot passively watches channels so it can answer with context instead of
# only the message that pinged it.
TICKER_SIZE = 8
DIGEST_INTERVAL = 600
DIGEST_MAX_ENTRIES = 4
HIGHLIGHT_MAX = 5
HIGHLIGHT_REACTION_THRESHOLD = 3
AWARENESS_CONTEXT_CHARS = 4000
PARTICIPANT_IDLE_TIMEOUT = 7200

# ── Weekly recap ───────────────────────────────────────────────────────────
# Reads a source channel and posts an LLM comment about it to a destination
# channel. Disabled unless both ids are set.
RECAP_SOURCE_CHANNEL_ID = int(os.getenv("RECAP_SOURCE_CHANNEL_ID", "0"))
RECAP_DEST_CHANNEL_ID = int(os.getenv("RECAP_DEST_CHANNEL_ID", "0"))
RECAP_DEPTH = int(os.getenv("RECAP_DEPTH", "50"))
RECAP_HOUR_UTC = int(os.getenv("RECAP_HOUR_UTC", "18"))
RECAP_WEEKDAY = int(os.getenv("RECAP_WEEKDAY", "6"))  # Mon=0 ... Sun=6
RECAP_ENABLED = bool(RECAP_SOURCE_CHANNEL_ID and RECAP_DEST_CHANNEL_ID)

# ── Paths ──────────────────────────────────────────────────────────────────
DATA_DIR = Path(os.getenv("DATA_DIR", Path(__file__).parent))
HISTORY_DIR = DATA_DIR / "history"
REMINDERS_FILE = DATA_DIR / "reminders.json"
HISTORY_MAX_BYTES = 5 * 1024 * 1024

HISTORY_DIR.mkdir(parents=True, exist_ok=True)

# ── HTTP interactions ──────────────────────────────────────────────────────
# Optional. Set an Interactions Endpoint URL in the Discord Developer Portal to
# use it; without DISCORD_PUBLIC_KEY the bot skips the HTTP server entirely and
# slash commands arrive over the gateway instead. See README.
INTERACTIONS_PORT = int(os.getenv("INTERACTIONS_PORT", "6100"))
INTERACTIONS_HOST = os.getenv("INTERACTIONS_HOST", "127.0.0.1")
INTERACTIONS_ENABLED = bool(DISCORD_PUBLIC_KEY)


def setup_logging():
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO"),
        format="%(asctime)s - %(levelname)s - %(name)s - %(message)s",
    )
    logging.getLogger("discord").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
