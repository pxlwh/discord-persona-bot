"""LLM calls, split across two providers that speak different dialects.

Text goes to an Anthropic-format endpoint, posted directly with aiohttp. That
endpoint wants `system` as its own top-level field and rejects system messages
inside `messages`, so the OpenAI-shaped history gets rewritten on the way out.
Doing it over raw aiohttp keeps the anthropic SDK out of the dependency tree for
the sake of one POST.

Vision goes to an OpenAI-format endpoint through the SDK, which handles the
multimodal content-parts shape.

Both are configured by URL, so either side can point at any compatible provider.
"""

import logging
import re
from io import BytesIO

import aiohttp
from openai import AsyncOpenAI
from PyPDF2 import PdfReader

from config import (
    MAX_RESPONSE_TOKENS,
    MODEL_TEXT,
    MODEL_VISION,
    PERSONA,
    SIMPLE_RESPONSE_TOKENS,
    TEXT_API_KEY,
    TEXT_BASE_URL,
)

logger = logging.getLogger("bot.llm")

PDF_MAX_PAGES = 5
PDF_MAX_CHARS = 3000

_IMAGE_REQUEST_RE = re.compile(
    r"^(generate|create|draw|make)\s+.*\b(image|picture|art|drawing)\b", re.I
)

_SIMPLE_PREFIXES = (
    "what is", "who is", "when is", "where is", "how many", "define", "explain",
    "tell me about", "what are", "can you tell me", "is it", "what's", "who's",
    "why is", "how does", "what's the",
)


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


async def query_vision(
    client: AsyncOpenAI, msgs: list, is_simple: bool, mood_state, channel_context: str = ""
) -> str:
    """Image-bearing turns. OpenAI chat format."""
    system, max_tokens = build_system_prompt(mood_state, is_simple, channel_context)
    resp = await client.chat.completions.create(
        model=MODEL_VISION,
        messages=[{"role": "system", "content": system}] + msgs,
        temperature=0.7,
        max_tokens=max_tokens,
        stream=False,
    )
    return (resp.choices[0].message.content or "").strip()


async def query_text(
    session: aiohttp.ClientSession,
    msgs: list,
    is_simple: bool,
    mood_state,
    channel_context: str = "",
) -> str:
    """Text turns. Anthropic-format endpoint, posted directly."""
    system, max_tokens = build_system_prompt(mood_state, is_simple, channel_context)

    # Anthropic format: no system role in messages, and content must be a string.
    outbound = []
    for m in msgs:
        if m.get("role") == "system":
            continue
        content = m.get("content")
        if isinstance(content, list):  # flatten stray multimodal parts to text
            content = " ".join(p.get("text", "") for p in content if p.get("type") == "text")
        outbound.append({"role": m["role"], "content": content})

    payload = {
        "model": MODEL_TEXT,
        "max_tokens": max_tokens,
        "system": system,
        "messages": outbound,
        "temperature": 0.7,
    }
    headers = {
        "Authorization": f"Bearer {TEXT_API_KEY}",
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    async with session.post(
        f"{TEXT_BASE_URL}/v1/messages",
        json=payload,
        headers=headers,
        timeout=aiohttp.ClientTimeout(total=60),
    ) as r:
        data = await r.json()

    blocks = data.get("content")
    if blocks:
        return "".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
    raise RuntimeError(f"text provider error: {data.get('error') or data}")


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
