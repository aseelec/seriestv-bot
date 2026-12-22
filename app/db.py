from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

import aiosqlite

UTC = timezone.utc

SCHEMA = """
CREATE TABLE IF NOT EXISTS series (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS episodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    series_id INTEGER NOT NULL REFERENCES series(id) ON DELETE CASCADE,
    episode_number INTEGER NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    source_chat_id INTEGER NOT NULL,
    source_message_id INTEGER NOT NULL,
    file_id TEXT,
    media_type TEXT NOT NULL DEFAULT 'video',
    added_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    deleted_at TEXT,
    deleted_from_channel INTEGER NOT NULL DEFAULT 0,
    UNIQUE (series_id, episode_number)
);
CREATE INDEX IF NOT EXISTS idx_episodes_series ON episodes(series_id, episode_number);
CREATE INDEX IF NOT EXISTS idx_episodes_expires ON episodes(expires_at);

CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    username TEXT,
    first_name TEXT,
    joined_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS deliveries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    episode_id INTEGER NOT NULL,
    delivered_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_deliveries_user ON deliveries(user_id, delivered_at);
CREATE INDEX IF NOT EXISTS idx_deliveries_episode ON deliveries(episode_id);

CREATE TABLE IF NOT EXISTS pending_media (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    file_id TEXT,
    media_type TEXT NOT NULL,
    caption TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (chat_id, message_id)
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def utcnow() -> datetime:
    return datetime.now(UTC)


def to_iso(dt: datetime | None = None) -> str:
    return (dt or utcnow()).astimezone(UTC).replace(microsecond=0).isoformat()


def parse_iso(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


class Database:
    def __init__(self, path: str) -> None:
        self.path = path
        self._conn: aiosqlite.Connection | None = None
        self._write_lock = asyncio.Lock()

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database is not connected")
        return self._conn

    async def connect(self) -> None:
        if self.path != ":memory:":
            Path(self.path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute("PRAGMA synchronous=NORMAL")
        await self._conn.execute("PRAGMA foreign_keys=ON")
        await self._conn.execute("PRAGMA busy_timeout=5000")
        await self._conn.executescript(SCHEMA)
        await self._conn.commit()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def _fetchone(self, sql: str, params: Iterable[Any] = ()) -> dict | None:
        cur = await self.conn.execute(sql, tuple(params))
        row = await cur.fetchone()
        await cur.close()
        return dict(row) if row is not None else None

    async def _fetchall(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        cur = await self.conn.execute(sql, tuple(params))
        rows = await cur.fetchall()
        await cur.close()
        return [dict(r) for r in rows]

    async def _scalar(self, sql: str, params: Iterable[Any] = ()) -> Any:
        cur = await self.conn.execute(sql, tuple(params))
        row = await cur.fetchone()
        await cur.close()
        if row is None:
            return None
        return row[0]

    # ---- settings -------------------------------------------------------

    async def get_setting(self, key: str) -> str | None:
        value = await self._scalar("SELECT value FROM settings WHERE key = ?", (key,))
        return str(value) if value is not None else None

    async def set_setting(self, key: str, value: str) -> None:
        async with self._write_lock:
            await self.conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            await self.conn.commit()

    # ---- users ----------------------------------------------------------

    async def upsert_user(self, user_id: int, username: str | None, first_name: str | None) -> None:
        now = to_iso()
        async with self._write_lock:
            await self.conn.execute(
                "INSERT INTO users (user_id, username, first_name, joined_at, last_seen_at) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET "
                "username = excluded.username, first_name = excluded.first_name, "
                "last_seen_at = excluded.last_seen_at",
                (user_id, username, first_name, now, now),
            )
            await self.conn.commit()

    # ---- series ---------------------------------------------------------

    async def create_series(self, title: str, description: str = "") -> int:
        async with self._write_lock:
            cur = await self.conn.execute(
                "INSERT INTO series (title, description, created_at) VALUES (?, ?, ?)",
                (title.strip(), description.strip(), to_iso()),
            )
            await self.conn.commit()
            series_id = cur.lastrowid
            await cur.close()
        return int(series_id)

    async def list_series(self, active_only: bool = True) -> list[dict]:
        sql = (
            "SELECT s.*, "
            "(SELECT COUNT(*) FROM episodes e WHERE e.series_id = s.id "
            " AND e.deleted_at IS NULL AND e.expires_at > ?) AS active_episodes "
            "FROM series s "
        )
        params: list[Any] = [to_iso()]
        if active_only:
            sql += "WHERE s.is_active = 1 "
        sql += "ORDER BY s.sort_order ASC, s.id ASC"
        return await self._fetchall(sql, params)

    async def get_series(self, series_id: int) -> dict | None:
        return await self._fetchone("SELECT * FROM series WHERE id = ?", (series_id,))

    async def set_series_active(self, series_id: int, active: bool) -> bool:
        async with self._write_lock:
            cur = await self.conn.execute(
                "UPDATE series SET is_active = ? WHERE id = ?",
                (1 if active else 0, series_id),
            )
            await self.conn.commit()
            changed = cur.rowcount > 0
            await cur.close()
        return changed

    async def delete_series(self, series_id: int) -> bool:
        async with self._write_lock:
            cur = await self.conn.execute("DELETE FROM series WHERE id = ?", (series_id,))
            await self.conn.commit()
            changed = cur.rowcount > 0
            await cur.close()
        return changed

    # ---- episodes -------------------------------------------------------

    async def add_episode(
        self,
        *,
        series_id: int,
        episode_number: int,
        title: str,
        source_chat_id: int,
        source_message_id: int,
        file_id: str | None,
        media_type: str,
        ttl_days: int,
    ) -> dict:
        now = utcnow()
        expires = now + timedelta(days=ttl_days)
        async with self._write_lock:
            await self.conn.execute(
                "INSERT INTO episodes (series_id, episode_number, title, source_chat_id, "
                "source_message_id, file_id, media_type, added_at, expires_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(series_id, episode_number) DO UPDATE SET "
                "title = excluded.title, source_chat_id = excluded.source_chat_id, "
                "source_message_id = excluded.source_message_id, file_id = excluded.file_id, "
                "media_type = excluded.media_type, added_at = excluded.added_at, "
                "expires_at = excluded.expires_at, deleted_at = NULL, deleted_from_channel = 0",
                (
                    series_id,
                    episode_number,
                    title.strip(),
                    source_chat_id,
                    source_message_id,
                    file_id,
                    media_type,
                    to_iso(now),
                    to_iso(expires),
                ),
            )
            await self.conn.commit()
        episode = await self._fetchone(
            "SELECT e.*, s.title AS series_title, s.is_active AS series_active "
            "FROM episodes e JOIN series s ON s.id = e.series_id "
            "WHERE e.series_id = ? AND e.episode_number = ?",
            (series_id, episode_number),
        )
        assert episode is not None
        return episode

    async def list_episodes(self, series_id: int, now: datetime | None = None) -> list[dict]:
        return await self._fetchall(
            "SELECT * FROM episodes WHERE series_id = ? AND deleted_at IS NULL "
            "AND expires_at > ? ORDER BY episode_number DESC",
            (series_id, to_iso(now)),
        )

    async def get_episode(self, episode_id: int) -> dict | None:
        return await self._fetchone(
            "SELECT e.*, s.title AS series_title, s.is_active AS series_active "
            "FROM episodes e JOIN series s ON s.id = e.series_id WHERE e.id = ?",
            (episode_id,),
        )

    async def next_episode_number(self, series_id: int) -> int:
        value = await self._scalar(
            "SELECT COALESCE(MAX(episode_number), 0) + 1 FROM episodes WHERE series_id = ?",
            (series_id,),
        )
        return int(value or 1)

    async def due_episodes(self, now: datetime | None = None) -> list[dict]:
        return await self._fetchall(
            "SELECT * FROM episodes WHERE deleted_at IS NULL AND expires_at <= ?",
            (to_iso(now),),
        )

    async def mark_episode_deleted(self, episode_id: int, from_channel: bool) -> None:
        async with self._write_lock:
            await self.conn.execute(
                "UPDATE episodes SET deleted_at = ?, deleted_from_channel = ? WHERE id = ?",
                (to_iso(), 1 if from_channel else 0, episode_id),
            )
            await self.conn.commit()

    # ---- deliveries -----------------------------------------------------

    async def record_delivery(self, user_id: int, episode_id: int) -> None:
        async with self._write_lock:
            await self.conn.execute(
                "INSERT INTO deliveries (user_id, episode_id, delivered_at) VALUES (?, ?, ?)",
                (user_id, episode_id, to_iso()),
            )
            await self.conn.commit()

    # ---- pending channel media -----------------------------------------

    async def save_pending_media(
        self,
        chat_id: int,
        message_id: int,
        file_id: str | None,
        media_type: str,
        caption: str,
    ) -> int:
        async with self._write_lock:
            await self.conn.execute(
                "INSERT INTO pending_media (chat_id, message_id, file_id, media_type, caption, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(chat_id, message_id) DO UPDATE SET "
                "file_id = excluded.file_id, media_type = excluded.media_type, "
                "caption = excluded.caption, created_at = excluded.created_at",
                (chat_id, message_id, file_id, media_type, caption, to_iso()),
            )
            await self.conn.commit()
        value = await self._scalar(
            "SELECT id FROM pending_media WHERE chat_id = ? AND message_id = ?",
            (chat_id, message_id),
        )
        return int(value)

    async def get_pending_media(self, pending_id: int) -> dict | None:
        return await self._fetchone("SELECT * FROM pending_media WHERE id = ?", (pending_id,))

    async def delete_pending_media(self, pending_id: int) -> None:
        async with self._write_lock:
            await self.conn.execute("DELETE FROM pending_media WHERE id = ?", (pending_id,))
            await self.conn.commit()

    async def cleanup_old_pending_media(self, days: int = 7) -> int:
        cutoff = to_iso(utcnow() - timedelta(days=days))
        async with self._write_lock:
            cur = await self.conn.execute("DELETE FROM pending_media WHERE created_at < ?", (cutoff,))
            await self.conn.commit()
            removed = cur.rowcount
            await cur.close()
        return int(removed or 0)

    # ---- stats ----------------------------------------------------------

    async def stats(self, today_start_iso: str) -> dict[str, int]:
        now = to_iso()
        return {
            "users_total": int(await self._scalar("SELECT COUNT(*) FROM users") or 0),
            "users_today": int(
                await self._scalar("SELECT COUNT(*) FROM users WHERE joined_at >= ?", (today_start_iso,)) or 0
            ),
            "series_total": int(await self._scalar("SELECT COUNT(*) FROM series") or 0),
            "series_active": int(await self._scalar("SELECT COUNT(*) FROM series WHERE is_active = 1") or 0),
            "episodes_active": int(
                await self._scalar(
                    "SELECT COUNT(*) FROM episodes WHERE deleted_at IS NULL AND expires_at > ?",
                    (now,),
                )
                or 0
            ),
            "episodes_total": int(
                await self._scalar("SELECT COUNT(*) FROM episodes WHERE deleted_at IS NULL") or 0
            ),
            "episodes_deleted": int(
                await self._scalar("SELECT COUNT(*) FROM episodes WHERE deleted_at IS NOT NULL") or 0
            ),
            "deliveries_total": int(await self._scalar("SELECT COUNT(*) FROM deliveries") or 0),
            "deliveries_today": int(
                await self._scalar(
                    "SELECT COUNT(*) FROM deliveries WHERE delivered_at >= ?", (today_start_iso,)
                )
                or 0
            ),
        }
