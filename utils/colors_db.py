"""Color-role registry per guild — extends grants.db."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "grants.db"


def _conn():
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    return c


def init() -> None:
    with _conn() as c:
        c.execute(
            """CREATE TABLE IF NOT EXISTS color_roles (
                 guild_id TEXT NOT NULL,
                 idx      INTEGER NOT NULL,
                 name     TEXT NOT NULL,
                 hex      TEXT NOT NULL,
                 role_id  TEXT,
                 PRIMARY KEY (guild_id, idx)
               )"""
        )


def upsert(guild_id: str, idx: int, name: str, hex_: str, role_id: str | None) -> None:
    with _conn() as c:
        c.execute(
            """INSERT INTO color_roles(guild_id, idx, name, hex, role_id)
                 VALUES(?,?,?,?,?)
               ON CONFLICT(guild_id, idx) DO UPDATE SET
                 name = excluded.name,
                 hex = excluded.hex,
                 role_id = COALESCE(excluded.role_id, color_roles.role_id)""",
            (str(guild_id), int(idx), name, hex_, str(role_id) if role_id else None),
        )


def get(guild_id: str, idx: int) -> dict | None:
    with _conn() as c:
        r = c.execute(
            "SELECT * FROM color_roles WHERE guild_id = ? AND idx = ?",
            (str(guild_id), int(idx)),
        ).fetchone()
    return dict(r) if r else None


def list_guild(guild_id: str) -> list[dict]:
    with _conn() as c:
        rows = c.execute(
            "SELECT * FROM color_roles WHERE guild_id = ? ORDER BY idx ASC",
            (str(guild_id),),
        ).fetchall()
    return [dict(r) for r in rows]


def all_role_ids_for(guild_id: str) -> set[int]:
    return {int(r["role_id"]) for r in list_guild(guild_id) if r.get("role_id")}


def export_json(guild_id: str) -> str:
    return json.dumps(
        {"guild_id": str(guild_id), "colors": list_guild(guild_id)},
        ensure_ascii=False,
    )


def import_json(guild_id: str, payload: str) -> int:
    data = json.loads(payload)
    rows = data.get("colors", []) if isinstance(data, dict) else data
    n = 0
    with _conn() as c:
        for r in rows:
            c.execute(
                """INSERT INTO color_roles(guild_id, idx, name, hex, role_id)
                     VALUES(?,?,?,?,?)
                   ON CONFLICT(guild_id, idx) DO UPDATE SET
                     name = excluded.name,
                     hex = excluded.hex,
                     role_id = excluded.role_id""",
                (
                    str(guild_id),
                    int(r["idx"]),
                    r["name"],
                    r["hex"],
                    str(r["role_id"]) if r.get("role_id") else None,
                ),
            )
            n += 1
    return n


def clear(guild_id: str) -> int:
    with _conn() as c:
        cur = c.execute("DELETE FROM color_roles WHERE guild_id = ?", (str(guild_id),))
    return cur.rowcount
