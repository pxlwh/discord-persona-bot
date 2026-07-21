"""LLM calls, spoken in whichever dialect the configured endpoint expects.

Two request/response shapes are worth supporting: Anthropic's `/v1/messages`
and OpenAI's `/chat/completions`. So there are two posters, and the format
resolved in config.py picks one per side. Text and vision are configured
independently, so you can run Anthropic text with OpenAI vision, or either
dialect on both. Neither side is married to a vendor.

Both posters go out over plain aiohttp. One transport, no vendor SDK, and the
whole dialect difference is the two functions below.

Messages are built OpenAI-shaped everywhere else in the codebase, because that
is what history stores. `_to_anthropic` rewrites them on the way out: the system
prompt moves to a top-level field, and image_url parts become image blocks.
"""

import json
import logging
import re
from io import BytesIO

import aiohttp
from PyPDF2 import PdfReader

from config import (
    MAX_RESPONSE_TOKENS,
    MODEL_TEXT,
    MODEL_VISION,
    PERSONA,
    SIMPLE_RESPONSE_TOKENS,
    TEXT_API_KEY,
    TEXT_BASE_URL,
    TEXT_FORMAT,
    VISION_API_KEY,
    VISION_BASE_URL,
    VISION_FORMAT,
)

logger = logging.getLogger("bot.llm")

PDF_MAX_PAGES = 5
PDF_MAX_CHARS = 3000

REQUEST_TIMEOUT = 60

_IMAGE_REQUEST_RE = re.compile(
    r"^(generate|create|draw|make)\s+.*\b(image|picture|art|drawing)\b", re.I
)

_SIMPLE_PREFIXES = (
    "what is", "who is", "when is", "where is", "how many", "define", "explain",
    "tell me about", "what are", "can you tell me", "is it", "what's", "who's",
    "why is", "how does", "what's the",
)


class LLMError(RuntimeError):
    """A non-2xx response, or a 2xx with nothing usable in it.

    Both dialects get funnelled into this so callers don't have to know which
    one answered.
    """


def is_image_request(content: str) -> bool:
    return bool(_IMAGE_REQUEST_RE.search(content))


def is_simple_question(content: str) -> bool:
    """Rough triage: short/lookup questions get a smaller token ceiling.

    Not about correctness, about not letting a one-line question bill for a
    2000-token answer.
    """
    c = content.lower().strip()
    if len(c.split()) < 8:
        return True
    if c.startswith(_SIMPLE_PREFIXES):
        return True
    return len(c.split()) <= 5 and c.endswith("?")


def build_system_prompt(mood_state, is_simple: bool, channel_context: str = "") -> tuple[str, int]:
    """Persona prompt + current mood + whatever the bot has seen in the channel."""
    mood = mood_state.get_mood()
    prompt = PERSONA.system_prompt
    description = PERSONA.moods.get(mood)
    if description:
        prompt += f"\n\nCurrent mood: {description}"
    if channel_context:
        prompt += (
            "\n\nYou've been quietly observing this channel. Here's what you know:\n\n"
            + channel_context
        )
    return prompt, (SIMPLE_RESPONSE_TOKENS if is_simple else MAX_RESPONSE_TOKENS)


# ── Dialect translation ────────────────────────────────────────────────────


def _to_openai(msgs: list, system: str | None) -> list:
    """Already the native shape. The system prompt just rides in as a message."""
    out = [m for m in msgs if m.get("role") != "system"]
    if system:
        out = [{"role": "system", "content": system}] + out
    return out


def _to_anthropic(msgs: list) -> list:
    """OpenAI-shaped messages -> Anthropic content blocks.

    Three things differ: system messages aren't allowed inside `messages` (the
    caller lifts that to a top-level field), images are `source` blocks rather
    than `image_url`, and empty content is rejected outright.

    The trailing leading-turn trim duplicates history.start_at_user on purpose.
    Stored history maintains that invariant itself, but this function is also
    handed lists assembled on the fly (chat.py splices in the image turn, the
    recap builds its own), so it does not assume its input came from there.
    """
    out = []
    for m in msgs:
        if m.get("role") == "system":
            continue
        content = m.get("content")

        if isinstance(content, list):
            blocks = []
            for part in content:
                kind = part.get("type")
                if kind == "text" and part.get("text"):
                    blocks.append({"type": "text", "text": part["text"]})
                elif kind == "image_url":
                    url = (part.get("image_url") or {}).get("url")
                    if url:
                        blocks.append(
                            {"type": "image", "source": {"type": "url", "url": url}}
                        )
            if blocks:
                out.append({"role": m["role"], "content": blocks})
            continue

        text = (content or "").strip()
        if text:
            out.append({"role": m["role"], "content": text})

    while out and out[0]["role"] != "user":
        out.pop(0)
    return out


# ── Posters ────────────────────────────────────────────────────────────────


# OpenAI renamed max_tokens to max_completion_tokens for its reasoning models and
# rejects the old name outright, while everything else still wants max_tokens.
# Which one applies isn't visible from the URL (openrouter takes either;
# api.openai.com depends on the model), so the first rejection settles it and the
# answer sticks for the life of the process.
_openai_token_field = "max_tokens"


def _wants_completion_tokens(data) -> bool:
    return "max_completion_tokens" in json.dumps(data) if data else False


def _error_message(status: int, data) -> str:
    """Both dialects nest the human-readable reason at error.message."""
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict) and err.get("message"):
            return f"{status}: {err['message']}"
        if isinstance(err, str):
            return f"{status}: {err}"
    return f"{status}: {str(data)[:300]}"


def _anthropic_headers(api_key: str) -> dict:
    """x-api-key, not Authorization.

    Anthropic reads `Authorization: Bearer` as an OAuth token, so an API key
    sent that way fails against api.anthropic.com. x-api-key is what the
    official SDK sends, which means any endpoint claiming this format has to
    accept it (verified against z.ai's shim, which takes either).
    """
    return {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }


async def _post_anthropic(
    session: aiohttp.ClientSession,
    base_url: str,
    api_key: str,
    model: str,
    system: str | None,
    msgs: list,
    max_tokens: int,
) -> str:
    # Anthropic base URLs stop before the version segment (api.anthropic.com,
    # api.z.ai/api/anthropic), so the path goes on here.
    payload = {
        "model": model,
        "max_tokens": max_tokens,
        "messages": _to_anthropic(msgs),
        "temperature": 0.7,
    }
    if system:
        payload["system"] = system

    async with session.post(
        f"{base_url.rstrip('/')}/v1/messages",
        json=payload,
        headers=_anthropic_headers(api_key),
        timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
    ) as r:
        status = r.status
        data = await r.json(content_type=None)

    if status != 200:
        raise LLMError(_error_message(status, data))

    blocks = data.get("content") or []
    text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
    if not text:
        raise LLMError(f"empty response (stop_reason={data.get('stop_reason')})")
    return text


async def _post_openai(
    session: aiohttp.ClientSession,
    base_url: str,
    api_key: str,
    model: str,
    system: str | None,
    msgs: list,
    max_tokens: int,
) -> str:
    global _openai_token_field

    # OpenAI base URLs include the version segment by convention
    # (openrouter.ai/api/v1, api.openai.com/v1), so only the route goes on here.
    headers = {
        "Authorization": f"Bearer {api_key}",
        "content-type": "application/json",
    }

    for attempt in range(2):
        payload = {
            "model": model,
            _openai_token_field: max_tokens,
            "messages": _to_openai(msgs, system),
            "temperature": 0.7,
            "stream": False,
        }
        async with session.post(
            f"{base_url.rstrip('/')}/chat/completions",
            json=payload,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
        ) as r:
            status = r.status
            data = await r.json(content_type=None)

        if status == 200:
            break
        if attempt == 0 and _wants_completion_tokens(data):
            logger.info("provider rejected max_tokens; switching to max_completion_tokens")
            _openai_token_field = "max_completion_tokens"
            continue
        raise LLMError(_error_message(status, data))

    choices = data.get("choices") or []
    if not choices:
        raise LLMError("empty response (no choices)")
    text = ((choices[0].get("message") or {}).get("content") or "").strip()
    if not text:
        raise LLMError(f"empty response (finish_reason={choices[0].get('finish_reason')})")
    return text


async def _complete(
    fmt: str,
    session: aiohttp.ClientSession,
    base_url: str,
    api_key: str,
    model: str,
    system: str | None,
    msgs: list,
    max_tokens: int,
) -> str:
    poster = _post_anthropic if fmt == "anthropic" else _post_openai
    return await poster(session, base_url, api_key, model, system, msgs, max_tokens)


# ── Public calls ───────────────────────────────────────────────────────────


async def query_text(
    session: aiohttp.ClientSession,
    msgs: list,
    is_simple: bool,
    mood_state,
    channel_context: str = "",
) -> str:
    """Text turns, in whichever dialect TEXT_BASE_URL speaks."""
    system, max_tokens = build_system_prompt(mood_state, is_simple, channel_context)
    return await _complete(
        TEXT_FORMAT, session, TEXT_BASE_URL, TEXT_API_KEY, MODEL_TEXT,
        system, msgs, max_tokens,
    )


async def complete_vision(
    session: aiohttp.ClientSession,
    msgs: list,
    system: str | None,
    max_tokens: int,
) -> str:
    """Raw vision call for callers that supply their own prompt (see the recap)."""
    return await _complete(
        VISION_FORMAT, session, VISION_BASE_URL, VISION_API_KEY, MODEL_VISION,
        system, msgs, max_tokens,
    )


async def query_vision(
    session: aiohttp.ClientSession,
    msgs: list,
    is_simple: bool,
    mood_state,
    channel_context: str = "",
) -> str:
    """Image-bearing turns, in whichever dialect VISION_BASE_URL speaks."""
    system, max_tokens = build_system_prompt(mood_state, is_simple, channel_context)
    return await complete_vision(session, msgs, system, max_tokens)


def extract_text_from_pdf(b: bytes) -> str:
    """First few pages of a PDF as plain text.

    Descends from the upstream project (see README credits).
    """
    reader = PdfReader(BytesIO(b))
    text = ""
    for page in reader.pages[:PDF_MAX_PAGES]:
        if len(text) >= PDF_MAX_CHARS:
            break
        extracted = page.extract_text()
        if extracted:
            text += extracted
    if not text:
        raise ValueError("No text extracted from PDF")
    return text[:PDF_MAX_CHARS]
