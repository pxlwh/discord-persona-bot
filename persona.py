"""Persona loading and validation.

The bot's entire personality lives in one TOML file: its name, what it answers to,
its system prompt, its moods and when they surface, its canned replies, and its
reaction triggers. No personality is hardcoded anywhere else. Swap the file, get a
different bot; the code never changes.

Validation is strict and fails at startup rather than at 3am mid-conversation: a
mood pool referencing a mood you deleted is a typo, not a runtime surprise.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

# Replies the code will look up by name. A persona must define all of them, so a
# half-written persona fails loudly at load instead of KeyError-ing on first use.
REQUIRED_REPLIES = {
    "forget",           # history cleared
    "reminder_set",     # reminder accepted; may use {text} and {human}
    "mood_report",      # /mood output; may use {name} and {mood}
    "stats_footer",     # footer on the /stats embed
    "recap_running",    # owner kicked off a manual recap
    "recap_empty",      # recap found nothing to talk about
    "recap_failed",     # recap blew up; may use {error}
    "image_unsupported",
    "dice_invalid",     # unparseable dice expression
    "guild_only",       # command used outside a server
    "guild_missing",    # server not in the bot's cache
    "error_generic",    # catch-all failure shown to the user
}


@dataclass(frozen=True)
class MoodWindow:
    """A UTC hour window and the moods that can surface during it.

    Repeat a mood in `pool` to weight it: ["tired", "tired", "shy"] picks tired
    two times out of three.
    """

    from_hour: int
    to_hour: int
    pool: tuple[str, ...]

    def covers(self, hour: int) -> bool:
        if self.from_hour <= self.to_hour:
            return self.from_hour <= hour < self.to_hour
        return hour >= self.from_hour or hour < self.to_hour  # wraps midnight


@dataclass(frozen=True)
class ReactionTrigger:
    pattern: re.Pattern
    emoji: str


@dataclass(frozen=True)
class Persona:
    name: str
    system_prompt: str
    moods: dict[str, str]
    default_mood: str
    fatigue_mood: str
    mood_schedule: tuple[MoodWindow, ...]
    replies: dict[str, str]
    recap_prompt: str
    wake_pattern: re.Pattern | None = None
    reactions: tuple[ReactionTrigger, ...] = field(default_factory=tuple)

    def mood_pool(self, hour: int) -> tuple[str, ...]:
        for window in self.mood_schedule:
            if window.covers(hour):
                return window.pool
        return (self.default_mood,)

    def reply(self, key: str, **fmt) -> str:
        return self.replies[key].format(**fmt)


class PersonaError(ValueError):
    """Raised when a persona file is missing or malformed."""


def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise PersonaError(msg)


def load_persona(path: str | Path) -> Persona:
    path = Path(path)
    _require(path.is_file(), f"persona file not found: {path}")

    with path.open("rb") as fh:
        try:
            raw = tomllib.load(fh)
        except tomllib.TOMLDecodeError as e:
            raise PersonaError(f"{path}: invalid TOML: {e}") from e

    name = raw.get("name")
    _require(isinstance(name, str) and name.strip(), f"{path}: 'name' must be a non-empty string")

    system_prompt = raw.get("system_prompt")
    _require(
        isinstance(system_prompt, str) and system_prompt.strip(),
        f"{path}: 'system_prompt' must be a non-empty string",
    )

    moods = raw.get("moods") or {}
    _require(isinstance(moods, dict) and moods, f"{path}: [moods] must define at least one mood")
    for key, desc in moods.items():
        _require(
            isinstance(desc, str) and desc.strip(),
            f"{path}: mood '{key}' must map to a non-empty description",
        )

    default_mood = raw.get("default_mood")
    _require(
        default_mood in moods,
        f"{path}: default_mood '{default_mood}' is not defined in [moods]",
    )
    fatigue_mood = raw.get("fatigue_mood", default_mood)
    _require(
        fatigue_mood in moods,
        f"{path}: fatigue_mood '{fatigue_mood}' is not defined in [moods]",
    )

    windows = []
    for entry in raw.get("mood_schedule", []):
        for key in ("from_hour", "to_hour", "pool"):
            _require(key in entry, f"{path}: [[mood_schedule]] entry missing '{key}'")
        fh_, th_ = entry["from_hour"], entry["to_hour"]
        _require(
            isinstance(fh_, int) and 0 <= fh_ <= 23,
            f"{path}: from_hour must be an int 0..23, got {fh_!r}",
        )
        _require(
            isinstance(th_, int) and 0 <= th_ <= 24,
            f"{path}: to_hour must be an int 0..24, got {th_!r}",
        )
        pool = entry["pool"]
        _require(
            isinstance(pool, list) and pool,
            f"{path}: mood_schedule pool for {fh_}-{th_} must be a non-empty list",
        )
        for mood in pool:
            _require(
                mood in moods,
                f"{path}: mood_schedule {fh_}-{th_} references unknown mood '{mood}'",
            )
        windows.append(MoodWindow(fh_, th_, tuple(pool)))

    replies = raw.get("replies") or {}
    _require(isinstance(replies, dict), f"{path}: [replies] must be a table")
    missing = REQUIRED_REPLIES - set(replies)
    _require(not missing, f"{path}: [replies] missing required keys: {', '.join(sorted(missing))}")
    for key, val in replies.items():
        _require(isinstance(val, str), f"{path}: reply '{key}' must be a string")

    recap = raw.get("recap") or {}
    recap_prompt = recap.get("prompt", "")
    _require(isinstance(recap_prompt, str), f"{path}: [recap].prompt must be a string")

    # Wake words are matched as whole words, case-insensitively. Mentions and replies
    # always wake the bot regardless; this is the extra "say my name" path.
    wake_words = raw.get("wake_words") or []
    _require(isinstance(wake_words, list), f"{path}: 'wake_words' must be a list")
    wake_pattern = None
    if wake_words:
        alts = "|".join(re.escape(str(w)) for w in wake_words if str(w).strip())
        if alts:
            wake_pattern = re.compile(rf"\b({alts})\b", re.I)

    triggers = []
    for entry in raw.get("reactions", []):
        for key in ("pattern", "emoji"):
            _require(key in entry, f"{path}: [[reactions]] entry missing '{key}'")
        try:
            compiled = re.compile(entry["pattern"], re.I)
        except re.error as e:
            raise PersonaError(f"{path}: reaction pattern {entry['pattern']!r} is invalid: {e}") from e
        triggers.append(ReactionTrigger(compiled, str(entry["emoji"])))

    return Persona(
        name=name.strip(),
        system_prompt=system_prompt.strip(),
        moods=dict(moods),
        default_mood=default_mood,
        fatigue_mood=fatigue_mood,
        mood_schedule=tuple(windows),
        replies=dict(replies),
        recap_prompt=recap_prompt.strip(),
        wake_pattern=wake_pattern,
        reactions=tuple(triggers),
    )
