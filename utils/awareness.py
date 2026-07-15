import time
import re
import logging
from collections import deque
from dataclasses import dataclass, field

from config import (
    TICKER_SIZE, DIGEST_INTERVAL, DIGEST_MAX_ENTRIES,
    HIGHLIGHT_MAX, HIGHLIGHT_REACTION_THRESHOLD,
    AWARENESS_CONTEXT_CHARS, PARTICIPANT_IDLE_TIMEOUT,
)

logger = logging.getLogger("bot.awareness")

STOPWORDS = frozenset(
    "the a an is was are were i you it that this to of in for and but or so not do "
    "don't just like yeah lol lmao ok okay lmfao bruh nah ye yea im its my me he she "
    "they them their we our your what who how where when why have has had be been am "
    "will would could should can did does get got on at by with from up out no yes".split()
)


@dataclass(slots=True)
class TickerEntry:
    author_name: str
    author_id: int
    content: str
    timestamp: float
    has_attachment: bool
    attachment_type: str  # "image", "video", "file", or ""
    reply_to: str | None


@dataclass(slots=True)
class DigestEntry:
    summary: str
    timeframe: str
    participant_names: list[str]
    created_at: float


@dataclass(slots=True)
class HighlightEntry:
    author_name: str
    content: str
    reason: str
    timestamp: float
    message_id: int


@dataclass(slots=True)
class ParticipantInfo:
    display_name: str
    message_count: int = 0
    last_seen: float = 0.0
    recent_topics: list[str] = field(default_factory=list)


class ChannelAwareness:
    def __init__(self, channel_id: int):
        self.channel_id = channel_id
        self.ticker: deque[TickerEntry] = deque(maxlen=TICKER_SIZE)
        self.digest: list[DigestEntry] = []
        self.highlights: deque[HighlightEntry] = deque(maxlen=HIGHLIGHT_MAX)
        self.participants: dict[int, ParticipantInfo] = {}
        self._pending: list[TickerEntry] = []
        self._last_digest_time = time.time()
        # Track recent message IDs for reaction-based highlights
        self._recent_messages: dict[int, TickerEntry] = {}

    def observe(self, entry: TickerEntry):
        self.ticker.append(entry)
        self._pending.append(entry)
        self._recent_messages[id(entry)] = entry  # crude tracking

        # Update participant
        p = self.participants.get(entry.author_id)
        if p is None:
            p = ParticipantInfo(display_name=entry.author_name)
            self.participants[entry.author_id] = p
        p.display_name = entry.author_name
        p.message_count += 1
        p.last_seen = entry.timestamp

        # Extract topic fragment
        topic = _extract_topic(entry.content)
        if topic:
            p.recent_topics.append(topic)
            p.recent_topics = p.recent_topics[-3:]

        # Check for highlight-worthy content
        if entry.has_attachment:
            kind = entry.attachment_type or "file"
            self.highlights.append(HighlightEntry(
                author_name=entry.author_name,
                content=entry.content or f"[shared {kind}]",
                reason=f"shared {kind}",
                timestamp=entry.timestamp,
                message_id=0,
            ))
        elif len(entry.content) > 500:
            self.highlights.append(HighlightEntry(
                author_name=entry.author_name,
                content=entry.content[:200] + "...",
                reason="long message",
                timestamp=entry.timestamp,
                message_id=0,
            ))

        # Prune idle participants
        now = entry.timestamp
        stale = [uid for uid, pi in self.participants.items()
                 if now - pi.last_seen > PARTICIPANT_IDLE_TIMEOUT]
        for uid in stale:
            del self.participants[uid]

        # Maybe cut digest
        if (now - self._last_digest_time > DIGEST_INTERVAL
                and len(self._pending) >= 3):
            self._cut_digest(now)

    def add_reaction_highlight(self, message_id: int, author_name: str,
                                content: str, reaction_count: int, timestamp: float):
        if reaction_count >= HIGHLIGHT_REACTION_THRESHOLD:
            # Don't duplicate
            for h in self.highlights:
                if h.message_id == message_id:
                    h.reason = f"{reaction_count} reactions"
                    return
            self.highlights.append(HighlightEntry(
                author_name=author_name,
                content=content[:200],
                reason=f"{reaction_count} reactions",
                timestamp=timestamp,
                message_id=message_id,
            ))

    def _cut_digest(self, now: float):
        if not self._pending:
            return

        names = list({e.author_name for e in self._pending})
        topics = []
        for e in self._pending:
            t = _extract_topic(e.content)
            if t:
                topics.append(t)

        # Build summary
        name_str = _format_names(names)
        if topics:
            # Group similar topics by shared words
            top_topics = _top_topics(topics, limit=3)
            summary = f"{name_str} discussed {', '.join(top_topics)}"
        else:
            count = len(self._pending)
            summary = f"{count} messages from {name_str}"

        age = now - self._pending[0].timestamp
        timeframe = _format_age(age)

        self.digest.append(DigestEntry(
            summary=summary,
            timeframe=timeframe,
            participant_names=names,
            created_at=now,
        ))
        if len(self.digest) > DIGEST_MAX_ENTRIES:
            self.digest = self.digest[-DIGEST_MAX_ENTRIES:]

        self._pending.clear()
        self._last_digest_time = now


# Module-level state
awareness: dict[int, ChannelAwareness] = {}


def get_awareness(channel_id: int) -> ChannelAwareness:
    if channel_id not in awareness:
        awareness[channel_id] = ChannelAwareness(channel_id)
    return awareness[channel_id]


def build_awareness_context(channel_id: int) -> str:
    ca = awareness.get(channel_id)
    if ca is None or (not ca.ticker and not ca.digest):
        return ""

    sections = []
    budget = AWARENESS_CONTEXT_CHARS
    now = time.time()

    # Ticker — always included
    if ca.ticker:
        lines = []
        for e in ca.ticker:
            prefix = f"(replying to {e.reply_to}) " if e.reply_to else ""
            text = e.content[:300] if e.content else ""
            if e.has_attachment and not text:
                text = f"[shared {e.attachment_type or 'file'}]"
            elif e.has_attachment:
                text += f" [{e.attachment_type or 'attachment'}]"
            lines.append(f'- {e.author_name}: {prefix}"{text}"')
        ticker_block = "Right now:\n" + "\n".join(lines)
        sections.append(ticker_block)
        budget -= len(ticker_block)

    # Digest
    if ca.digest and budget > 200:
        lines = []
        for d in ca.digest:
            age = now - d.created_at
            timeframe = _format_age(age)
            lines.append(f"- ~{timeframe} ago: {d.summary}")
        digest_block = "Recently:\n" + "\n".join(lines)
        if len(digest_block) > budget:
            digest_block = digest_block[:budget]
        sections.append(digest_block)
        budget -= len(digest_block)

    # Participants
    if ca.participants and budget > 100:
        parts = []
        for uid, p in sorted(ca.participants.items(), key=lambda x: -x[1].last_seen):
            idle = now - p.last_seen
            if idle < 120:
                status = "active"
            elif idle < 600:
                status = f"idle ~{int(idle // 60)} min"
            else:
                status = f"idle ~{int(idle // 3600)}h" if idle > 3600 else f"idle ~{int(idle // 60)} min"
            parts.append(f"{p.display_name} ({status})")
            if len(parts) >= 8:
                break
        participant_block = "Who's around: " + ", ".join(parts)
        if len(participant_block) <= budget:
            sections.append(participant_block)
            budget -= len(participant_block)

    # Highlights
    if ca.highlights and budget > 100:
        lines = []
        for h in list(ca.highlights)[-3:]:
            lines.append(f"- {h.author_name}'s message ({h.reason}): \"{h.content[:100]}\"")
        highlight_block = "Notable:\n" + "\n".join(lines)
        if len(highlight_block) <= budget:
            sections.append(highlight_block)

    return "\n\n".join(sections)


def _extract_topic(content: str) -> str:
    if not content:
        return ""
    # Strip mentions, URLs, emoji
    cleaned = re.sub(r"<[@#!&]?\d+>", "", content)
    cleaned = re.sub(r"https?://\S+", "", cleaned)
    cleaned = re.sub(r"<a?:\w+:\d+>", "", cleaned)
    words = [w.lower().strip(".,!?;:'\"()[]{}") for w in cleaned.split()]
    words = [w for w in words if w and w not in STOPWORDS and len(w) > 1]
    if len(words) < 2:
        return ""
    return " ".join(words[:6])


def _top_topics(topics: list[str], limit: int = 3) -> list[str]:
    if not topics:
        return []
    # Simple: just take the most common words across topics
    word_count: dict[str, int] = {}
    for t in topics:
        for w in t.split():
            word_count[w] = word_count.get(w, 0) + 1
    top_words = sorted(word_count, key=word_count.get, reverse=True)[:limit * 2]
    # Group into short phrases
    result = []
    used = set()
    for t in topics:
        t_words = set(t.split())
        if t_words & set(top_words) and t not in used:
            result.append(t)
            used.add(t)
            if len(result) >= limit:
                break
    return result or topics[:limit]


def _format_names(names: list[str]) -> str:
    if len(names) == 1:
        return names[0]
    elif len(names) == 2:
        return f"{names[0]} and {names[1]}"
    else:
        return f"{names[0]}, {names[1]}, and {len(names) - 2} others"


def _format_age(seconds: float) -> str:
    if seconds < 120:
        return "just now"
    elif seconds < 3600:
        return f"{int(seconds // 60)} min"
    else:
        return f"{int(seconds // 3600)}h {int((seconds % 3600) // 60)}m"
