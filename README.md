# discord-persona-bot

A self-hosted Discord LLM bot whose entire personality is **one TOML file**. Swap
the file, get a different bot. No code changes, no forks, no prompt buried in a
Python string.

```toml
name = "Ferris"
wake_words = ["ferris"]
system_prompt = """
You are Ferris, a night-shift lighthouse keeper who somehow ended up in a
Discord server. Dry, unhurried, faintly amused by everything...
"""

default_mood = "quiet"

[moods]
quiet = "Low and unhurried. Short answers. Comfortable with silence."
wry   = "Feeling dry. A little teasing, mildly amused, still economical."

# Night owl: quiet in the small hours, wry through the evening.
[[mood_schedule]]
from_hour = 22
to_hour = 6
pool = ["quiet", "weathered", "weathered"]

[replies]
forget = "*taps the log twice* forgotten. clean slate."

[[reactions]]
pattern = "\\b(fog|foggy|mist)\\b"
emoji = "🌫️"
```

Two personas ship with it: `personas/default.toml` (a plain assistant) and
`personas/example_character.toml` (Ferris, above). Same code, different bot.

## What it does

- **Conversation** with per-user history, on mention, reply, or a wake word.
- **Moods that drift on a clock.** Time-of-day weighted pools, not a reroll per
  message, so it reads as a thing with a state rather than a slot machine.
- **Ping fatigue.** Spam it and it goes terse. A bot with no patience reads as a
  vending machine.
- **Channel awareness.** It passively watches, so it can answer with context
  instead of just the message that pinged it.
- **Vision**, PDF text extraction, dice, reminders, server stats, mod commands,
  self-service color roles, and a weekly channel recap.
- **HTTP interactions** with Ed25519 signature verification, or plain gateway if
  you'd rather not expose an endpoint.

## Design decisions worth a look

**The persona is data, not code.** Every string the bot says lives in the TOML,
including error messages. The loader validates on startup and refuses to run a
broken persona rather than `KeyError`-ing at 3am:

```
personas/mine.toml: mood_schedule 0-12 references unknown mood 'sleepy'
personas/mine.toml: [replies] missing required keys: dice_invalid, guild_only
```

**Two API dialects over one transport.** Text and vision each point at any
endpoint speaking either the Anthropic messages format or the OpenAI chat
format, configured separately, so you can run Anthropic text with OpenAI vision
or the same dialect on both. Everything goes out over one `aiohttp` session.
The entire difference between the two is a pair of ~30-line posters plus a
message rewriter, which is less code than one provider SDK, and supporting both
dialects via SDKs would have meant carrying two. Vision is optional; with no
key, images get a polite decline instead of a stack trace.

**The dialect guess is overridable.** `TEXT_FORMAT` and `VISION_FORMAT` default
to `auto`, which sniffs the URL. That covers the common providers and gets a
proxy at `llm.internal/v1` wrong, so setting either to `anthropic` or `openai`
always wins over the guess.

**One rename is learned rather than configured.** OpenAI's reasoning models
reject `max_tokens` and want `max_completion_tokens`, while everything else
still wants `max_tokens`, and no URL tells you which. Adding a third env var for
it would push the guess onto whoever deploys this, so instead the first
rejection flips the field name and the answer sticks for the process.

**Images never enter stored history.** They go to the model, but attachment URLs
expire, so a replayed history would 404 on the next turn. Only the text is kept.

**The recap fetches deeper than it needs.** Filtering ignored users *after* a
50-message read silently shrinks the recap, so it reads 100 and stops at 50 kept.

**Everything is opt-in.** No public key, no HTTP server. No recap channels, no
recap cog. A minimal `.env` is a token and one API key.

## Setup

```sh
git clone https://github.com/pxlwh/discord-persona-bot
cd discord-persona-bot
pip install -r requirements.txt
cp .env.example .env      # add DISCORD_TOKEN + TEXT_API_KEY
python bot.py
```

Then edit `personas/default.toml`, or point `PERSONA_FILE` at your own.

### Slash commands over HTTPS (optional)

By default slash commands arrive over the gateway and nothing is exposed. To
receive them as signed HTTP POSTs instead, set `DISCORD_PUBLIC_KEY` and point the
Developer Portal's Interactions Endpoint URL at `https://your.domain/interactions`.

The bot listens on `127.0.0.1:6100`; terminate TLS in front of it:

```nginx
location /interactions {
    proxy_pass http://127.0.0.1:6100/interactions;
    proxy_read_timeout 5s;
}
```

Discord requires a response within 3 seconds, so every command acks immediately
(deferred, type 5) and finishes the work in the background via webhook. Signature
verification is mandatory and happens before anything else; unsigned requests get
a 401.

Two things that will bite you, both learned the hard way:

- Setting an Interactions Endpoint URL means **the gateway stops delivering slash
  commands entirely.** discord.py warns about this at startup. Clear the URL and
  delivery silently reverts to the gateway.
- Delete the endpoint's DNS record and it stays broken for up to your zone's
  **SOA minimum** after you restore it, because resolvers cache NXDOMAIN. The
  record's own TTL is irrelevant. Symptom: "The application didn't respond in
  time" while every local test passes.

## Layout

```
bot.py              entry point, cog loading, optional HTTP server
persona.py          persona schema, loading, validation
personas/           the personalities (default + example character)
config.py           env only; no personality lives here
http_server.py      Ed25519-verified interactions endpoint
cogs/               chat, mood, awareness, dice, reminders, stats, mod, colors, recap
utils/              LLM dialects, history, awareness, color storage
tests/              persona loading and validation
```

## Tests

```sh
pip install pytest && pytest
```

No API keys or token needed: `persona.py` doesn't import `config.py`, so the
validation suite runs on a fresh clone.

## Credits

Started as a fork of **[Grok-Discord-Bot](https://github.com/AnthonyBauld/Grok-Discord-Bot)**
by Anthony Bauld (MIT). That original was a single 223-line `bot.py` doing Grok
chat and PDF extraction. This is a rewrite: the cog architecture, persona system,
moods, awareness, dual-provider routing, and HTTP interactions server are new.
The PDF text extractor and the question-length heuristic in `utils/llm.py` still
descend from that original.

## License

MIT, see [LICENSE](LICENSE). Retains the upstream copyright.
