import json
import logging
from pathlib import Path
from config import HISTORY_DIR, HISTORY_MAX_BYTES, MAX_HISTORY_CHARS

logger = logging.getLogger("bot.history")

conversation_history: dict[int, list] = {}


def _hpath(uid: int) -> Path:
    return HISTORY_DIR / f"{uid}.json"


def load_user_history(uid: int) -> list:
    p = _hpath(uid)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return []
    return []


def save_user_history(uid: int, msgs: list) -> list:
    while msgs:
        if len(json.dumps(msgs, ensure_ascii=False).encode()) <= HISTORY_MAX_BYTES:
            break
        msgs = start_at_user(msgs[2:] if len(msgs) >= 2 else msgs[1:])
    try:
        _hpath(uid).write_text(json.dumps(msgs, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        logger.error(f"save_user_history: {e}")
    return msgs


def get_history(uid: int) -> list:
    if uid not in conversation_history:
        conversation_history[uid] = load_user_history(uid)
    return conversation_history[uid]


def clear_user_history(uid: int):
    conversation_history.pop(uid, None)
    p = _hpath(uid)
    if p.exists():
        p.unlink()


def start_at_user(msgs: list) -> list:
    """Drop leading turns until the history opens on a user message.

    Both trimmers below cut from the front, which can land mid-exchange on an
    assistant turn. A conversation that opens with the bot answering nothing is
    wrong in any dialect, and the Anthropic format rejects it outright, so the
    trimmers restore the invariant instead of leaving each provider to cope.
    Costs at most one orphaned turn that had lost its question anyway.
    """
    i = 0
    while i < len(msgs) and msgs[i].get("role") != "user":
        i += 1
    return msgs[i:]


def truncate_history(msgs: list, max_chars: int = MAX_HISTORY_CHARS) -> list:
    total, out = 0, []
    for msg in reversed(msgs):
        n = len(msg["content"])
        if total + n <= max_chars:
            out.append(msg)
            total += n
        else:
            break
    return start_at_user(list(reversed(out)))
