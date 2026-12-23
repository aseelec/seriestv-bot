import unittest

from app.db import Database
from app.delivery import deliver_episode


class G:
    async def allow(self, r):
        return True


class B:
    def __init__(self):
        self.calls = []

    async def send_video(self, **kw):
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
    async def test_thumbnail_stored_and_delivery_uses_copy_message(self):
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
        # re-adding same quality without thumbnail keeps the existing thumbnail for the worker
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
        # Telegram ignores sendVideo's thumbnail param with a file_id, so delivery must copy
        # the source post (the worker re-uploads it with the cover photo and clears thumbnail).
        self.assertEqual(kind, "copy_message")
        self.assertNotIn("thumbnail", kw)
        self.assertEqual(kw["caption"], "تفضل الحلقة 12 🌹")
        self.assertEqual(kw["from_chat_id"], -1)
        self.assertEqual(kw["message_id"], 6)
        await db.close()

    async def test_copy_failure_falls_back_to_file_id(self):
        db = Database(":memory:")
        await db.connect()
        sid = await db.create_series("سكرة الحب")
        ep = await db.add_episode(
            series_id=sid, episode_number=12, title="", source_chat_id=-1,
            source_message_id=5, file_id="vid", media_type="video", ttl_days=7,
            quality="720", thumbnail="thumb1",
        )

        class B2(B):
            async def copy_message(self, **kw):
                from aiogram.exceptions import TelegramBadRequest

                raise TelegramBadRequest(method=None, message="Bad Request: message to copy not found")

        state = S()
        state.bot = B2()
        result = await deliver_episode(state, 42, ep)
        self.assertTrue(result.ok)
        self.assertEqual([c[0] for c in state.bot.calls], ["send_video"])
        self.assertEqual(state.bot.calls[0][1]["video"], "vid")
        self.assertEqual(state.db.deliveries, [(42, int(ep["id"]))])
        await db.close()


if __name__ == "__main__":
    unittest.main()
