import tempfile
import unittest
from pathlib import Path

from app.db import Database, to_iso, utcnow
from app.handlers.user import _quality_screen
from app.utils import (
    DEFAULT_QUALITY,
    clean_caption,
    normalize_quality,
    parse_quality,
    parse_series_marker,
)


class QualityParsingTest(unittest.TestCase):
    def test_default_is_720(self) -> None:
        self.assertEqual(DEFAULT_QUALITY, "720")
        self.assertEqual(parse_quality("#s2e59"), "720")
        self.assertEqual(parse_quality("#s2e59 الحلقة 59"), "720")
        self.assertEqual(parse_quality(""), "720")
        self.assertEqual(parse_quality(None), "720")

    def test_quality_tokens(self) -> None:
        self.assertEqual(parse_quality("#s2e59 480p"), "480")
        self.assertEqual(parse_quality("#s2e59_480"), "480")
        self.assertEqual(parse_quality("#s2e59-480"), "480")
        self.assertEqual(parse_quality("#s2e59 720p"), "720")
        self.assertEqual(parse_quality("#s2e59 1080"), "1080")
        self.assertEqual(parse_quality("#s2e59 1080p"), "1080")
        self.assertEqual(parse_quality("#s2e59_1080"), "1080")
        self.assertEqual(parse_quality("#s2e59 جودة 1080"), "1080")
        self.assertEqual(parse_quality("الحلقة 59 #s2e59 480p"), "480")
        self.assertEqual(parse_quality("#s2e٥٩ ٤٨٠p"), "480")
        self.assertEqual(parse_quality("#s2e٥٩ ١٠٨٠"), "1080")

    def test_episode_number_is_not_quality(self) -> None:
        self.assertEqual(parse_quality("#s2e480"), "720")
        self.assertEqual(parse_series_marker("#s2e480"), (2, 480))
        self.assertEqual(parse_quality("#s2e1080"), "720")
        self.assertEqual(parse_series_marker("#s2e1080"), (2, 1080))

    def test_marker_with_quality_suffix(self) -> None:
        self.assertEqual(parse_series_marker("#s2e59 480p"), (2, 59))
        self.assertEqual(parse_series_marker("#s2e59_480"), (2, 59))
        self.assertEqual(parse_series_marker("#s3e1-720"), (3, 1))
        self.assertEqual(parse_series_marker("#s2e59 1080"), (2, 59))

    def test_normalize_quality(self) -> None:
        self.assertEqual(normalize_quality("480"), "480")
        self.assertEqual(normalize_quality("480p"), "480")
        self.assertEqual(normalize_quality("720P"), "720")
        self.assertEqual(normalize_quality("1080"), "1080")
        self.assertEqual(normalize_quality("1080p"), "1080")
        self.assertEqual(normalize_quality("1080P"), "1080")
        self.assertIsNone(normalize_quality("360"))
        self.assertIsNone(normalize_quality("عنوان"))
        self.assertIsNone(normalize_quality(""))

    def test_clean_caption_drops_quality(self) -> None:
        self.assertEqual(clean_caption("#s2e59 480p الحلقة 59"), "الحلقة 59")
        self.assertEqual(clean_caption("#s2e59_480"), "")
        self.assertEqual(clean_caption("#s2e59 1080p الحلقة 59"), "الحلقة 59")
        self.assertEqual(clean_caption("#s2e59 1080"), "")


class QualityDatabaseTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(str(Path(self.tmp.name) / "quality.db"))
        await self.db.connect()

    async def asyncTearDown(self) -> None:
        await self.db.close()
        self.tmp.cleanup()

    async def _add(self, series_id: int, number: int, quality: str, message_id: int) -> dict:
        return await self.db.add_episode(
            series_id=series_id,
            episode_number=number,
            quality=quality,
            title="",
            source_chat_id=-1001,
            source_message_id=message_id,
            file_id=f"f{message_id}",
            media_type="video",
            ttl_days=7,
        )

    async def test_dual_quality_rows_and_grouping(self) -> None:
        series_id = await self.db.create_series("حب اسود")
        ep720 = await self._add(series_id, 59, "720", 1)
        ep480 = await self._add(series_id, 59, "480", 2)
        self.assertNotEqual(ep720["id"], ep480["id"])
        self.assertEqual(ep720["quality"], "720")
        self.assertEqual(ep480["quality"], "480")
        self.assertEqual(await self.db.next_episode_number(series_id), 60)

        all_rows = await self.db.list_episodes(series_id)
        self.assertEqual(len(all_rows), 2)

        choices = await self.db.list_episode_numbers(series_id)
        self.assertEqual(len(choices), 1)
        self.assertEqual(choices[0]["episode_number"], 59)
        self.assertEqual(choices[0]["qualities"], ["720", "480"])
        self.assertEqual(choices[0]["episode"]["id"], ep720["id"])

        active = await self.db.list_active_qualities(series_id, 59)
        self.assertEqual([r["quality"] for r in active], ["720", "480"])

        by_quality = await self.db.get_episode_by_number(series_id, 59, "480")
        assert by_quality is not None
        self.assertEqual(by_quality["id"], ep480["id"])
        default_pick = await self.db.get_episode_by_number(series_id, 59)
        assert default_pick is not None
        self.assertEqual(default_pick["quality"], "720")

        listed = await self.db.list_series()
        self.assertEqual(listed[0]["active_episodes"], 1)
        self.assertEqual(await self.db.series_qualities(series_id), ["720", "480"])
        stats = await self.db.stats(to_iso(utcnow()))
        self.assertEqual(stats["episodes_active"], 1)

        # Re-posting the same quality replaces that row only.
        replaced = await self._add(series_id, 59, "480", 3)
        self.assertEqual(replaced["id"], ep480["id"])
        self.assertEqual(replaced["source_message_id"], 3)
        self.assertEqual(len(await self.db.list_active_qualities(series_id, 59)), 2)

        # Deleting one quality leaves the other.
        result = await self.db.delete_episode(int(ep720["id"]))
        self.assertEqual(result["episodes"], 1)
        remaining = await self.db.list_active_qualities(series_id, 59)
        self.assertEqual([r["quality"] for r in remaining], ["480"])
        self.assertEqual(await self.db.series_qualities(series_id), ["480"])

    async def test_three_qualities_with_1080(self) -> None:
        series_id = await self.db.create_series("حب اسود")
        await self._add(series_id, 59, "480", 1)
        await self._add(series_id, 59, "720", 2)
        await self._add(series_id, 59, "1080", 3)

        active = await self.db.list_active_qualities(series_id, 59)
        self.assertEqual([r["quality"] for r in active], ["1080", "720", "480"])
        self.assertEqual(await self.db.series_qualities(series_id), ["1080", "720", "480"])
        choices = await self.db.list_episode_numbers(series_id)
        self.assertEqual(choices[0]["qualities"], ["1080", "720", "480"])
        default_pick = await self.db.get_episode_by_number(series_id, 59)
        assert default_pick is not None
        self.assertEqual(default_pick["quality"], "1080")

        episode = {
            "id": 1,
            "series_id": series_id,
            "episode_number": 59,
            "series_title": "حب اسود",
        }
        _, keyboard = _quality_screen(episode, active)
        self.assertEqual(
            [b.text for b in keyboard.inline_keyboard[0]], ["1080", "720", "480"]
        )

        # With only two qualities available, only those two buttons appear.
        gone = await self.db.get_episode_by_number(series_id, 59, "1080")
        assert gone is not None
        await self.db.delete_episode(int(gone["id"]))
        two = await self.db.list_active_qualities(series_id, 59)
        self.assertEqual([r["quality"] for r in two], ["720", "480"])
        _, keyboard2 = _quality_screen(episode, two)
        self.assertEqual([b.text for b in keyboard2.inline_keyboard[0]], ["720", "480"])

    async def test_episodes_by_number_filter(self) -> None:
        series_id = await self.db.create_series("سكرة الحب")
        await self._add(series_id, 1, "720", 10)
        await self._add(series_id, 1, "480", 11)
        rows = await self.db.episodes_by_number(series_id, 1)
        self.assertEqual(len(rows), 2)
        one = await self.db.episodes_by_number(series_id, 1, "480")
        self.assertEqual(len(one), 1)
        self.assertEqual(one[0]["source_message_id"], 11)


class OldSqliteMigrationTest(unittest.IsolatedAsyncioTestCase):
    async def test_legacy_episodes_table_gets_quality(self) -> None:
        import aiosqlite

        tmp = tempfile.TemporaryDirectory()
        path = str(Path(tmp.name) / "legacy.db")
        legacy = await aiosqlite.connect(path)
        await legacy.executescript(
            """
            CREATE TABLE series (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                sort_order INTEGER NOT NULL DEFAULT 0,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );
            CREATE TABLE episodes (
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
            INSERT INTO series (id, title, created_at) VALUES (1, 'قديم', '2026-12-23T00:00:00+00:00');
            INSERT INTO episodes (id, series_id, episode_number, title, source_chat_id, source_message_id, file_id, media_type, added_at, expires_at)
            VALUES (5, 1, 7, '', -1001, 50, 'f50', 'video', '2026-12-23T00:00:00+00:00', '2030-01-01T00:00:00+00:00');
            """
        )
        await legacy.commit()
        await legacy.close()

        db = Database(path)
        await db.connect()
        try:
            old = await db.get_episode(5)
            assert old is not None
            self.assertEqual(old["quality"], "720")
            new = await db.add_episode(
                series_id=1,
                episode_number=7,
                quality="480",
                title="",
                source_chat_id=-1001,
                source_message_id=51,
                file_id="f51",
                media_type="video",
                ttl_days=7,
            )
            self.assertEqual(new["quality"], "480")
            self.assertEqual(len(await db.list_active_qualities(1, 7)), 2)
        finally:
            await db.close()
            tmp.cleanup()


class QualityScreenTest(unittest.TestCase):
    def test_quality_buttons_side_by_side(self) -> None:
        episode = {
            "id": 1,
            "series_id": 2,
            "episode_number": 59,
            "series_title": "حب اسود",
        }
        qualities = [{"id": 11, "quality": "720"}, {"id": 12, "quality": "480"}]
        text, keyboard = _quality_screen(episode, qualities)
        rows = keyboard.inline_keyboard
        self.assertEqual([b.text for b in rows[0]], ["720", "480"])
        self.assertEqual([b.callback_data for b in rows[0]], ["q:11", "q:12"])
        self.assertIn("الحلقة 59", text)
        self.assertIn("حب اسود", text)


if __name__ == "__main__":
    unittest.main()
