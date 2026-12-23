import asyncio
import unittest
from types import SimpleNamespace

from app.db import Database
from app.handlers.admin import admin_help_text
from app.handlers.admin_tags import (
    AdminMediaFilter,
    HasSeriesTag,
    build_admin_tag_router,
)
from app.state import AppState


class FakeMedia:
    def __init__(self, file_id: str) -> None:
        self.file_id = file_id


class FakeMessage:
    def __init__(
        self,
        *,
        user_id: int = 99,
        chat_id: int = 99,
        message_id: int = 1,
        text: str | None = None,
        caption: str | None = None,
        video: FakeMedia | None = None,
        document: FakeMedia | None = None,
    ) -> None:
        self.from_user = SimpleNamespace(id=user_id)
        self.chat = SimpleNamespace(id=chat_id)
        self.message_id = message_id
        self.text = text
        self.caption = caption
        self.video = video
        self.document = document
        self.animation = None
        self.answers: list[str] = []

    async def answer(self, text: str, **kwargs):
        self.answers.append(text)
        return None


class FakeBot:
    def __init__(self) -> None:
        self.next_id = 1000
        self.sent: list[dict] = []

    async def send_message(self, chat_id: int, text: str, **kwargs):
        self.next_id += 1
        self.sent.append({"chat_id": chat_id, "text": text, "kwargs": kwargs})
        return SimpleNamespace(message_id=self.next_id)

    async def delete_message(self, chat_id: int, message_id: int) -> None:
        return None


class TagUploadTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.bot = FakeBot()
        settings = SimpleNamespace(
            admin_ids=(99,), episode_ttl_days=7, default_channel_id=None
        )
        self.state = AppState(settings=settings, db=Database(":memory:"), bot=self.bot)
        await self.state.db.connect()
        self.series_id = await self.state.db.create_series("حب اسود")
        await self.state.db.create_series("سكرة الحب")
        router = build_admin_tag_router(self.state)
        self.handlers = {
            handler.callback.__name__: handler.callback
            for handler in router.message.handlers
        }
        self.handler_names = {
            handler.callback.__name__ for handler in router.message.handlers
        }

    async def asyncTearDown(self) -> None:
        await self.state.shutdown_tasks()
        await self.state.db.close()

    async def _send_text(self, text: str) -> FakeMessage:
        message = FakeMessage(text=text, message_id=1)
        await self.handlers["tag_upload_command"](message)
        return message

    async def _send_media(
        self,
        *,
        message_id: int,
        caption: str | None = None,
        file_id: str = "v1",
        doc: bool = False,
    ) -> FakeMessage:
        message = FakeMessage(
            message_id=message_id,
            caption=caption,
            video=None if doc else FakeMedia(file_id),
            document=FakeMedia(file_id) if doc else None,
        )
        await self.handlers["tag_media_upload"](message)
        if self.state._tasks:
            await asyncio.gather(*list(self.state._tasks))
        return message

    async def test_tag_text_then_forwarded_video_registers_1080(self) -> None:
        tag = await self._send_text(f"#s{self.series_id}e59 1080")
        pending = self.state.pending_add[99]
        self.assertEqual(pending["series_id"], self.series_id)
        self.assertEqual(pending["episode_number"], 59)
        self.assertEqual(pending["quality"], "1080")
        self.assertIn("1080", tag.answers[-1])

        media = await self._send_media(
            message_id=700,
            caption="حب اسود | حـ 59 | 1080p FHD",
            file_id="vid1080",
        )
        self.assertTrue(any("الحلقة 59 بجودة 1080p" in a for a in media.answers))
        self.assertFalse(any("مصغّرة" in a or "/skip" in a for a in media.answers))
        self.assertNotIn(99, self.state.pending_add)

        episode = await self.state.db.get_episode_by_number(self.series_id, 59)
        assert episode is not None
        self.assertEqual(episode["quality"], "1080")
        self.assertEqual(episode["source_message_id"], 700)
        self.assertEqual(episode["source_chat_id"], 99)
        self.assertEqual(episode["file_id"], "vid1080")
        self.assertEqual(await self.state.db.next_episode_number(self.series_id), 60)

    async def test_caption_tag_without_text_registers_1080(self) -> None:
        media = await self._send_media(
            message_id=701,
            caption=f"#s{self.series_id}e5 1080p",
            file_id="vid",
        )
        self.assertTrue(any("الحلقة 5 بجودة 1080p" in a for a in media.answers))
        episode = await self.state.db.get_episode_by_number(self.series_id, 5)
        assert episode is not None
        self.assertEqual(episode["quality"], "1080")

    async def test_forwarded_video_with_original_caption_saved_immediately(self) -> None:
        media = await self._send_media(
            message_id=720,
            caption="حب اسود | حـ 59 | 1080p FHD",
            file_id="vid_orig",
        )
        self.assertTrue(any("الحلقة 59 بجودة 1080p" in a for a in media.answers))
        self.assertFalse(any("مصغّرة" in a or "/skip" in a for a in media.answers))
        episode = await self.state.db.get_episode_by_number(self.series_id, 59)
        assert episode is not None
        self.assertEqual(episode["quality"], "1080")
        self.assertEqual(episode["source_message_id"], 720)
        self.assertEqual(episode["file_id"], "vid_orig")

    async def test_forwarded_video_with_tag_caption_defaults_to_720(self) -> None:
        media = await self._send_media(
            message_id=721, caption=f"#s{self.series_id}e7", file_id="vid720"
        )
        self.assertTrue(any("الحلقة 7 بجودة 720p" in a for a in media.answers))
        episode = await self.state.db.get_episode_by_number(self.series_id, 7)
        assert episode is not None
        self.assertEqual(episode["quality"], "720")

    async def test_document_upload_uses_default_quality(self) -> None:
        await self._send_text(f"#s{self.series_id}e6")
        media = await self._send_media(message_id=702, doc=True, file_id="doc6")
        self.assertTrue(any("بجودة 720p" in a for a in media.answers))
        episode = await self.state.db.get_episode_by_number(self.series_id, 6)
        assert episode is not None
        self.assertEqual(episode["quality"], "720")
        self.assertEqual(episode["media_type"], "document")

    async def test_replaces_same_quality_row(self) -> None:
        await self._send_text(f"#s{self.series_id}e59 1080")
        await self._send_media(message_id=703, file_id="first")
        first = await self.state.db.get_episode_by_number(self.series_id, 59)
        assert first is not None
        await self._send_text(f"#s{self.series_id}e59 1080")
        await self._send_media(message_id=704, file_id="second")
        second = await self.state.db.get_episode_by_number(self.series_id, 59)
        assert second is not None
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(second["source_message_id"], 704)
        self.assertEqual(second["file_id"], "second")
        active = await self.state.db.list_active_qualities(self.series_id, 59)
        self.assertEqual([r["quality"] for r in active], ["1080"])

    async def test_unknown_series_tag_replies(self) -> None:
        message = await self._send_text("#s99e59 1080")
        self.assertNotIn(99, self.state.pending_add)
        self.assertIn("ما في مسلسل", message.answers[-1])

    async def test_unknown_series_caption_video_replies(self) -> None:
        media = await self._send_media(message_id=722, caption="#s99e59 720", file_id="v")
        self.assertIn("ما في مسلسل", media.answers[-1])

    async def test_three_then_two_quality_screen_and_notifications(self) -> None:
        subscriber = 555
        await self.state.db.toggle_subscription(subscriber, self.series_id)
        for q, mid in (("1080", 710), ("720", 711)):
            await self._send_text(f"#s{self.series_id}e9 {q}")
            await self._send_media(message_id=mid, file_id=f"v{q}")
        notified = [m for m in self.bot.sent if m["chat_id"] == subscriber]
        self.assertEqual(len(notified), 1)
        self.assertIn("حلقة جديدة", notified[0]["text"])

        self.bot.sent.clear()
        await self._send_text(f"#s{self.series_id}e9 480")
        await self._send_media(message_id=712, file_id="v480")
        self.assertEqual([m for m in self.bot.sent if m["chat_id"] == subscriber], [])
        active = await self.state.db.list_active_qualities(self.series_id, 9)
        self.assertEqual([r["quality"] for r in active], ["1080", "720", "480"])

    async def test_filters(self) -> None:
        tag_filter = HasSeriesTag()
        self.assertTrue(await tag_filter(FakeMessage(text="#s2e59 1080")))
        self.assertFalse(await tag_filter(FakeMessage(text="مرحبا")))
        self.assertFalse(await tag_filter(FakeMessage(text="/start")))

        media_filter = AdminMediaFilter(self.state)
        self.assertTrue(await media_filter(FakeMessage(video=FakeMedia("v"))))
        self.state.pending_channel[99] = 1.0
        self.assertFalse(await media_filter(FakeMessage(video=FakeMedia("v"))))

    async def test_no_thumbnail_flow_left(self) -> None:
        self.assertNotIn("admin_photo", self.handler_names)
        self.assertNotIn("skip_thumbnail", self.handler_names)
        help_text = admin_help_text()
        self.assertNotIn("مصغّرة", help_text)
        self.assertNotIn("/skip", help_text)


if __name__ == "__main__":
    unittest.main()
