import io
import unittest

from aiogram.types import InputFile

from app.db import Database
from app.delivery import deliver_episode


class G:
    async def allow(self, r):
        return True


class B:
    def __init__(self):
        self.calls = []
        self.fail_send_video = False
        self.downloads = []

    async def download(self, file, destination=None, **kw):
        self.downloads.append(file)
        return io.BytesIO(b"\xff\xd8thumb\xff\xd9")

    async def send_video(self, **kw):
        if self.fail_send_video:
            raise RuntimeError("send_video failed")
        self.calls.append(("send_video", kw))

    async def copy_message(self, **kw):
        self.calls.append(("copy_message", kw))


class D:
    def __init__(self):
        self.deliveries = []

    async def record_delivery(self, u, e):
        self.deliveries.append((u, e))

    async def mark_episode_deleted(self, *a):
        raise AssertionError("should not be called")


class S:
    def __init__(self):
        self.bot = B()
        self.db = D()
        self.gate = G()


class ThumbnailTest(unittest.IsolatedAsyncioTestCase):
    async def test_thumbnail_stored_and_used_in_delivery(self):
        db = Database(":memory:")
        await db.connect()
        sid = await db.create_series("سكرة الحب")
        ep = await db.add_episode(
            series_id=sid, episode_number=12, title="", source_chat_id=-1,
            source_message_id=5, file_id="vid", media_type="video", ttl_days=7,
            quality="720", thumbnail="thumb1",
        )
        self.assertEqual(ep["thumbnail"], "thumb1")
        await db.set_episode_thumbnail(int(ep["id"]), "thumb2")
        ep2 = await db.get_episode(int(ep["id"]))
        self.assertEqual(ep2["thumbnail"], "thumb2")
        # re-adding same quality without thumbnail keeps existing thumbnail
        ep3 = await db.add_episode(
            series_id=sid, episode_number=12, title="", source_chat_id=-1,
            source_message_id=6, file_id="vid2", media_type="video", ttl_days=7,
            quality="720",
        )
        self.assertEqual(ep3["thumbnail"], "thumb2")
        state = S()
        result = await deliver_episode(state, 42, ep3)
        self.assertTrue(result.ok)
        kind, kw = state.bot.calls[0]
        self.assertEqual(kind, "send_video")
        # thumbnail must be an uploadable InputFile, not a raw file_id string
        self.assertIsInstance(kw["thumbnail"], InputFile)
        self.assertEqual(kw["thumbnail"].data, b"\xff\xd8thumb\xff\xd9")
        self.assertEqual(kw["video"], "vid2")
        self.assertEqual(kw["caption"], "تفضل الحلقة 12 🌹")
        # downloaded once; second delivery reuses the cached bytes
        result2 = await deliver_episode(state, 43, ep3)
        self.assertTrue(result2.ok)
        self.assertEqual(state.bot.downloads, ["thumb2"])
        await db.close()

    async def test_send_video_error_falls_back_to_copy_message(self):
        db = Database(":memory:")
        await db.connect()
        sid = await db.create_series("سكرة الحب")
        ep = await db.add_episode(
            series_id=sid, episode_number=12, title="", source_chat_id=-1,
            source_message_id=5, file_id="vid", media_type="video", ttl_days=7,
            quality="720", thumbnail="thumb_fallback",
        )
        state = S()
        state.bot.fail_send_video = True
        result = await deliver_episode(state, 42, ep)
        self.assertTrue(result.ok)
        self.assertEqual([c[0] for c in state.bot.calls], ["copy_message"])
        self.assertEqual(state.db.deliveries, [(42, int(ep["id"]))])
        await db.close()


if __name__ == "__main__":
    unittest.main()
