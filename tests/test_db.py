import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from app.db import Database, to_iso, utcnow


class DatabaseTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(str(Path(self.tmp.name) / "test.db"))
        await self.db.connect()

    async def asyncTearDown(self) -> None:
        await self.db.close()
        self.tmp.cleanup()

    async def test_series_episode_flow(self) -> None:
        series_id = await self.db.create_series("مسلسل", "وصف")
        episode = await self.db.add_episode(
            series_id=series_id,
            episode_number=1,
            title="الحلقة الأولى",
            source_chat_id=-1001,
            source_message_id=10,
            file_id="f1",
            media_type="video",
            ttl_days=7,
        )
        self.assertEqual(episode["episode_number"], 1)
        self.assertEqual(await self.db.next_episode_number(series_id), 2)
        self.assertEqual(len(await self.db.list_episodes(series_id)), 1)

        replaced = await self.db.add_episode(
            series_id=series_id,
            episode_number=1,
            title="جديدة",
            source_chat_id=-1001,
            source_message_id=11,
            file_id="f2",
            media_type="video",
            ttl_days=7,
        )
        self.assertEqual(replaced["source_message_id"], 11)

        series = await self.db.list_series()
        self.assertEqual(series[0]["active_episodes"], 1)

        await self.db.record_delivery(555, replaced["id"])
        stats = await self.db.stats(to_iso(utcnow() - timedelta(days=1)))
        self.assertEqual(stats["deliveries_total"], 1)

        await self.db.conn.execute(
            "UPDATE episodes SET expires_at = ? WHERE id = ?",
            (to_iso(utcnow() - timedelta(seconds=1)), replaced["id"]),
        )
        await self.db.conn.commit()
        due = await self.db.due_episodes()
        self.assertEqual(len(due), 1)
        await self.db.mark_episode_deleted(replaced["id"], True)
        self.assertEqual(await self.db.list_episodes(series_id), [])
        self.assertEqual(await self.db.next_episode_number(series_id), 2)

    async def test_delete_episode(self) -> None:
        series_id = await self.db.create_series("مسلسل للحذف")
        episode = await self.db.add_episode(
            series_id=series_id,
            episode_number=3,
            title="",
            source_chat_id=-1001,
            source_message_id=30,
            file_id="f3",
            media_type="video",
            ttl_days=7,
        )
        await self.db.record_delivery(777, episode["id"])
        await self.db.toggle_subscription(777, series_id)

        found = await self.db.get_episode_by_number(series_id, 3)
        self.assertIsNotNone(found)
        assert found is not None
        self.assertEqual(found["source_message_id"], 30)
        self.assertIsNone(await self.db.get_episode_by_number(series_id, 4))

        result = await self.db.delete_episode(int(episode["id"]))
        self.assertEqual(result, {"episodes": 1, "deliveries": 1})
        self.assertIsNone(await self.db.get_episode(int(episode["id"])))
        self.assertIsNone(await self.db.get_episode_by_number(series_id, 3))
        self.assertEqual(await self.db.list_episodes(series_id), [])
        self.assertTrue(await self.db.is_subscribed(777, series_id))
        stats = await self.db.stats(to_iso(utcnow() - timedelta(days=1)))
        self.assertEqual(stats["deliveries_total"], 0)

    async def test_settings_and_series_toggle(self) -> None:
        await self.db.set_setting("channel_id", "-100123")
        self.assertEqual(await self.db.get_setting("channel_id"), "-100123")
        series_id = await self.db.create_series("x")
        await self.db.set_series_active(series_id, False)
        self.assertEqual(await self.db.list_series(active_only=True), [])
        self.assertEqual(len(await self.db.list_series(active_only=False)), 1)
        self.assertTrue(await self.db.delete_series(series_id))


if __name__ == "__main__":
    unittest.main()
