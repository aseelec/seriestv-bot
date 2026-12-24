import tempfile
import unittest
from pathlib import Path

from aiogram import Bot

from app.config import Settings
from app.db import Database
from app.gate import AllowAllGate
from app.handlers.admin import (
    MAX_STATS_DOWNLOAD_SERIES_LINES,
    format_stats_message,
    build_admin_router,
)
from app.state import AppState


def _stats(**overrides) -> dict:
    base = {
        "users_total": 8908,
        "users_today": 12,
        "series_total": 3,
        "series_active": 3,
        "episodes_active": 9,
        "episodes_total": 12,
        "episodes_deleted": 4,
        "deliveries_total": 520,
        "deliveries_today": 70,
    }
    base.update(overrides)
    return base


class StatsFormatTest(unittest.TestCase):
    def test_sections_and_series_download_totals(self) -> None:
        text = format_stats_message(
            _stats(),
            [
                {
                    "series_id": 2,
                    "series_title": "حب اسود",
                    "episode_number": 59,
                    "quality": "720",
                    "deliveries": 120,
                    "last_delivered_at": "2026-12-24T10:00:00+00:00",
                },
                {
                    "series_id": 2,
                    "series_title": "حب اسود",
                    "episode_number": 59,
                    "quality": "1080",
                    "deliveries": 30,
                    "last_delivered_at": "2026-12-24T09:00:00+00:00",
                },
                {
                    "series_id": 2,
                    "series_title": "حب اسود",
                    "episode_number": 58,
                    "quality": "480",
                    "deliveries": 40,
                    "last_delivered_at": "2026-12-23T21:00:00+00:00",
                },
                {
                    "series_id": 3,
                    "series_title": "سكرة الحب",
                    "episode_number": 12,
                    "quality": "720",
                    "deliveries": 5,
                    "last_delivered_at": "2026-12-23T20:00:00+00:00",
                },
            ],
            [
                {"series_id": 2, "series_title": "حب اسود", "subscribers": 455},
                {"series_id": 3, "series_title": "سكرة الحب", "subscribers": 0},
            ],
        )
        self.assertIn("<b>الإحصاءات</b>", text)
        self.assertIn("المستخدمون: 8908 (اليوم 12)", text)
        self.assertIn("تحميلات كل مسلسل", text)
        # Totals per series, all episodes and qualities summed.
        self.assertIn("«حب اسود»: 190 تحميل", text)
        self.assertIn("«سكرة الحب»: 5 تحميل", text)
        self.assertNotIn("تحميلات كل حلقة", text)
        self.assertNotIn("1080p×", text)
        self.assertNotIn("حلقة 59", text)
        self.assertNotIn("حلقة 58", text)
        self.assertIn("مفعّلو الجرس", text)
        self.assertIn("«حب اسود»: 455", text)
        self.assertIn("«سكرة الحب»: 0", text)
        # Highest total first.
        self.assertLess(text.index("«حب اسود»: 190"), text.index("«سكرة الحب»: 5"))

    def test_empty_deliveries_and_subscriptions(self) -> None:
        text = format_stats_message(_stats(deliveries_total=0), [], [])
        self.assertIn("ما في تحميلات بعد.", text)
        self.assertIn("ما في مسلسلات.", text)

    def test_message_stays_short(self) -> None:
        rows = []
        for index in range(1, 16):
            for quality in ("480", "720", "1080"):
                rows.append(
                    {
                        "series_id": index,
                        "series_title": f"مسلسل {index}",
                        "episode_number": 1,
                        "quality": quality,
                        "deliveries": index * 10,
                        "last_delivered_at": f"2026-12-{index:02d}T10:00:00+00:00",
                    }
                )
        subs = [
            {"series_id": index, "series_title": f"مسلسل {index}", "subscribers": index}
            for index in range(1, 20)
        ]
        text = format_stats_message(_stats(), rows, subs)
        self.assertLessEqual(len(text.splitlines()), 40)
        shown = 15 - MAX_STATS_DOWNLOAD_SERIES_LINES
        hidden_total = sum(index * 30 for index in range(1, shown + 1))
        self.assertIn(f"و {shown} مسلسل ثاني ({hidden_total} تحميل).", text)
        self.assertIn("و 9 مسلسل ثاني.", text)
        # Highest total first: series 15 on top.
        self.assertIn("«مسلسل 15»: 450 تحميل", text)
        self.assertNotIn("«مسلسل 1»: 30 تحميل", text)


class StatsDbTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(str(Path(self.tmp.name) / "stats.db"))
        await self.db.connect()

    async def asyncTearDown(self) -> None:
        await self.db.close()
        self.tmp.cleanup()

    async def _add(self, series_id: int, number: int, quality: str) -> dict:
        return await self.db.add_episode(
            series_id=series_id,
            episode_number=number,
            quality=quality,
            title="",
            source_chat_id=-1001,
            source_message_id=number * 10,
            file_id="f",
            media_type="video",
            ttl_days=7,
        )

    async def test_delivery_breakdown_and_subscription_counts(self) -> None:
        love = await self.db.create_series("حب اسود")
        sakar = await self.db.create_series("سكرة الحب")
        ep59_720 = await self._add(love, 59, "720")
        ep59_1080 = await self._add(love, 59, "1080")
        ep12_720 = await self._add(sakar, 12, "720")

        await self.db.record_delivery(1, int(ep59_720["id"]))
        await self.db.record_delivery(2, int(ep59_720["id"]))
        await self.db.record_delivery(3, int(ep59_1080["id"]))
        await self.db.record_delivery(4, int(ep12_720["id"]))
        await self.db.toggle_subscription(1, love)
        await self.db.toggle_subscription(2, love)

        rows = await self.db.delivery_breakdown_by_episode()
        counts = {
            (row["series_title"], int(row["episode_number"]), row["quality"]): int(
                row["deliveries"]
            )
            for row in rows
        }
        self.assertEqual(
            counts,
            {
                ("حب اسود", 59, "720"): 2,
                ("حب اسود", 59, "1080"): 1,
                ("سكرة الحب", 12, "720"): 1,
            },
        )
        self.assertTrue(all(row["last_delivered_at"] for row in rows))

        subs = await self.db.subscription_counts()
        by_title = {row["series_title"]: int(row["subscribers"]) for row in subs}
        self.assertEqual(by_title, {"حب اسود": 2, "سكرة الحب": 0})

    async def test_stats_handler_is_registered(self) -> None:
        settings = Settings(
            bot_token="123456:TEST_TOKEN_abcdefghijklmnopqrstuvwxyz",
            default_channel_id=None,
            admin_ids=(1,),
            database_path=":memory:",
            episode_ttl_days=7,
            cleanup_hour=3,
            cleanup_minute=0,
            timezone="Africa/Khartoum",
            bot_mode="polling",
            webhook_base_url="",
            webhook_path="/telegram/webhook",
            webhook_secret="",
            port=8000,
            log_level="INFO",
        )
        state = AppState(
            settings=settings,
            db=self.db,
            bot=Bot(token=settings.bot_token),
            gate=AllowAllGate(),
        )
        router = build_admin_router(state)
        names = {handler.callback.__name__ for handler in router.message.handlers}
        self.assertIn("cmd_stats", names)

        # End to end on the database side: the three calls /stats makes.
        series_id = await self.db.create_series("حب اسود")
        episode = await self._add(series_id, 5, "1080")
        await self.db.record_delivery(10, int(episode["id"]))
        await self.db.toggle_subscription(10, series_id)
        breakdown = await self.db.delivery_breakdown_by_episode()
        subs = await self.db.subscription_counts()
        text = format_stats_message(
            await self.db.stats("2026-12-24T00:00:00+00:00"), breakdown, subs
        )
        self.assertIn("«حب اسود»: 1 تحميل", text)
        self.assertIn("«حب اسود»: 1", text)


if __name__ == "__main__":
    unittest.main()
