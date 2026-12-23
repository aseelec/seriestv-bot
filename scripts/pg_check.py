"""End-to-end check of the Postgres backend against DATABASE_URL.

Runs Database methods against a temporary series/episode and removes what it
created. Safe on a database that already holds real series (unique markers).
"""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from datetime import timedelta

from app.db import Database, to_iso, utcnow


async def main() -> int:
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        print("DATABASE_URL is not set")
        return 1
    marker = "ci-check-" + uuid.uuid4().hex[:10]
    setting_key = "ci_check_" + uuid.uuid4().hex[:10]
    user_id = 900000000000 + int(uuid.uuid4().int % 1000000)

    db = Database("data/unused.db", url)
    await db.connect()
    print("backend:", db.backend)
    assert db.is_postgres, "DATABASE_URL did not select the Postgres backend"

    series_id = await db.create_series(marker, "desc")
    episode = await db.add_episode(
        series_id=series_id,
        episode_number=1,
        title="الحلقة الأولى",
        source_chat_id=-1005912204319,
        source_message_id=1,
        file_id="f1",
        media_type="video",
        ttl_days=7,
    )
    assert episode["episode_number"] == 1, episode
    assert episode["quality"] == "720", episode
    assert episode["series_title"] == marker
    assert await db.next_episode_number(series_id) == 2

    replaced = await db.add_episode(
        series_id=series_id,
        episode_number=1,
        title="جديدة",
        source_chat_id=-1005912204319,
        source_message_id=2,
        file_id="f2",
        media_type="video",
        ttl_days=7,
    )
    assert replaced["source_message_id"] == 2, replaced

    # Dual quality: a second row for the same number, 480, next to the 720 one.
    ep480 = await db.add_episode(
        series_id=series_id,
        episode_number=1,
        quality="480",
        title="جودة 480",
        source_chat_id=-1005912204319,
        source_message_id=3,
        file_id="f3",
        media_type="video",
        ttl_days=7,
    )
    assert ep480["quality"] == "480" and ep480["id"] != replaced["id"], ep480

    listed = await db.list_series(active_only=False)
    mine = [row for row in listed if row["id"] == series_id]
    assert mine and mine[0]["active_episodes"] == 1, mine
    assert await db.series_qualities(series_id) == ["720", "480"]

    episodes = await db.list_episodes(series_id)
    assert len(episodes) == 2, episodes
    choices = await db.list_episode_numbers(series_id)
    assert len(choices) == 1 and choices[0]["qualities"] == ["720", "480"], choices
    assert [r["quality"] for r in await db.list_active_qualities(series_id, 1)] == ["720", "480"]
    picked = await db.get_episode_by_number(series_id, 1, "480")
    assert picked is not None and picked["source_message_id"] == 3, picked
    assert (await db.get_episode(replaced["id"]))["id"] == replaced["id"]

    assert await db.set_series_active(series_id, False)
    assert await db.get_series(series_id) is not None
    await db.set_series_active(series_id, True)

    await db.upsert_user(user_id, "ci_user", "CI")
    await db.record_delivery(user_id, replaced["id"])

    assert await db.toggle_subscription(user_id, series_id) is True
    assert await db.is_subscribed(user_id, series_id) is True
    assert user_id in await db.list_subscribers(series_id)
    assert await db.toggle_subscription(user_id, series_id) is False
    assert await db.is_subscribed(user_id, series_id) is False
    assert await db.toggle_subscription(user_id, series_id) is True

    pending_id = await db.save_pending_media(-1005912204319, 987654321, "f9", "video", marker)
    pending = await db.get_pending_media(pending_id)
    assert pending is not None and pending["caption"] == marker
    await db.delete_pending_media(pending_id)

    await db.set_setting(setting_key, "1")
    assert await db.get_setting(setting_key) == "1"

    stats = await db.stats(to_iso(utcnow() - timedelta(days=1)))
    assert stats["series_total"] >= 1 and stats["deliveries_total"] >= 1, stats

    await db._run(
        "UPDATE episodes SET expires_at = ? WHERE series_id = ? AND episode_number = 1",
        (to_iso(utcnow() - timedelta(seconds=1)), series_id),
    )
    due = [row for row in await db.due_episodes() if row["series_id"] == series_id]
    assert len(due) == 2, due
    for row in due:
        await db.mark_episode_deleted(int(row["id"]), True)
    assert await db.list_episodes(series_id) == []

    # Persistence across a reconnect (simulates a Render restart).
    await db.close()
    db2 = Database("data/unused.db", url)
    await db2.connect()
    series = await db2.get_series(series_id)
    assert series is not None and series["title"] == marker, series
    episode_after = await db2.get_episode(replaced["id"])
    assert episode_after is not None and episode_after["deleted_at"] is not None
    assert episode_after["quality"] == "720", episode_after

    # Cleanup everything this check created.
    assert await db2.delete_series(series_id) is True
    await db2._run("DELETE FROM deliveries WHERE user_id = ?", (user_id,))
    await db2._run("DELETE FROM users WHERE user_id = ?", (user_id,))
    await db2._run(
        "DELETE FROM pending_media WHERE chat_id = ? AND message_id = ?",
        (-1005912204319, 987654321),
    )
    await db2._run("DELETE FROM settings WHERE key = ?", (setting_key,))
    assert await db2.get_series(series_id) is None
    await db2.close()
    print("POSTGRES CHECK OK")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
