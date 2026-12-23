import unittest
from datetime import timedelta

from app.db import to_iso, utcnow
from app.delivery import deliver_episode, episode_caption


class FakeGate:
    async def allow(self, request) -> bool:
        return True


class FakeBot:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def copy_message(self, **kwargs):
        self.calls.append(kwargs)


class FakeDb:
    def __init__(self) -> None:
        self.deliveries: list[tuple[int, int]] = []

    async def record_delivery(self, user_id: int, episode_id: int) -> None:
        self.deliveries.append((user_id, episode_id))

    async def mark_episode_deleted(self, episode_id: int, from_channel: bool) -> None:
        raise AssertionError("should not be called")


class FakeState:
    def __init__(self) -> None:
        self.db = FakeDb()
        self.bot = FakeBot()
        self.gate = FakeGate()


def make_episode(**overrides) -> dict:
    episode = {
        "id": 7,
        "series_id": 2,
        "episode_number": 58,
        "series_title": "حب اسود",
        "source_chat_id": -1005912204319,
        "source_message_id": 123,
        "added_at": to_iso(utcnow()),
        "expires_at": to_iso(utcnow() + timedelta(days=7)),
        "deleted_at": None,
    }
    episode.update(overrides)
    return episode


class DeliveryCaptionTest(unittest.IsolatedAsyncioTestCase):
    async def test_caption_replaces_channel_caption(self) -> None:
        state = FakeState()
        result = await deliver_episode(state, 42, make_episode())
        self.assertTrue(result.ok)
        self.assertEqual(len(state.bot.calls), 1)
        call = state.bot.calls[0]
        self.assertEqual(call["caption"], "تفضل الحلقة 58 🌹")
        self.assertEqual(call["chat_id"], 42)
        self.assertEqual(call["from_chat_id"], -1005912204319)
        self.assertEqual(call["message_id"], 123)
        self.assertEqual(state.db.deliveries, [(42, 7)])

    async def test_episode_caption_format(self) -> None:
        self.assertEqual(episode_caption(1), "تفضل الحلقة 1 🌹")

    async def test_expired_episode_not_sent(self) -> None:
        state = FakeState()
        episode = make_episode(expires_at=to_iso(utcnow() - timedelta(seconds=1)))
        result = await deliver_episode(state, 42, episode)
        self.assertFalse(result.ok)
        self.assertEqual(result.reason, "expired")
        self.assertEqual(state.bot.calls, [])


if __name__ == "__main__":
    unittest.main()
