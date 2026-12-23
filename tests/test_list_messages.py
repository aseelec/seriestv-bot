import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import DeleteMessage

from app.db import Database
from app.state import AppState


class FakeMessage:
    def __init__(self, message_id: int) -> None:
        self.message_id = message_id


class FakeBot:
    def __init__(self) -> None:
        self.next_id = 100
        self.sent: list[dict] = []
        self.deleted: list[tuple[int, int]] = []
        self.refuse_delete: set[int] = set()

    async def send_message(self, chat_id: int, text: str, **kwargs):
        self.next_id += 1
        self.sent.append({"chat_id": chat_id, "text": text, **kwargs})
        return FakeMessage(self.next_id)

    async def delete_message(self, chat_id: int, message_id: int) -> None:
        if message_id in self.refuse_delete:
            raise TelegramBadRequest(
                method=DeleteMessage(chat_id=chat_id, message_id=message_id),
                message="Bad Request: message to delete not found",
            )
        self.deleted.append((chat_id, message_id))


class ListMessageStateTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.bot = FakeBot()
        self.state = AppState(
            settings=SimpleNamespace(admin_ids=(99,)),
            db=Database(":memory:"),
            bot=self.bot,
        )
        await self.state.db.connect()

    async def asyncTearDown(self) -> None:
        await self.state.db.close()

    async def test_new_list_message_deletes_previous_one(self) -> None:
        first = await self.state.send_list_message(7, "القائمة الأولى")
        assert first is not None
        second = await self.state.send_list_message(7, "القائمة الثانية")
        assert second is not None
        self.assertEqual(self.bot.deleted, [(7, first.message_id)])
        self.assertEqual(await self.state.db.get_last_list_message(7), second.message_id)

        # Another chat keeps its own list message.
        other = await self.state.send_list_message(8, "قائمة ثانية")
        assert other is not None
        self.assertEqual(self.bot.deleted, [(7, first.message_id)])
        self.assertEqual(await self.state.db.get_last_list_message(8), other.message_id)

    async def test_delete_error_is_ignored(self) -> None:
        first = await self.state.send_list_message(7, "الأولى")
        assert first is not None
        self.bot.refuse_delete.add(first.message_id)
        second = await self.state.send_list_message(7, "الثانية")
        assert second is not None
        self.assertEqual(self.bot.deleted, [])
        self.assertEqual(await self.state.db.get_last_list_message(7), second.message_id)

    async def test_adopt_edited_message_replaces_stored_one(self) -> None:
        first = await self.state.send_list_message(7, "قائمة")
        assert first is not None
        await self.state.adopt_list_message(7, 555)
        self.assertEqual(self.bot.deleted, [(7, first.message_id)])
        self.assertEqual(await self.state.db.get_last_list_message(7), 555)
        # Adopting the same message again deletes nothing.
        await self.state.adopt_list_message(7, 555)
        self.assertEqual(len(self.bot.deleted), 1)

    async def test_clear_list_message_deletes_and_forgets(self) -> None:
        sent = await self.state.send_list_message(7, "قائمة الحلقات")
        assert sent is not None
        self.assertTrue(await self.state.clear_list_message(7))
        self.assertEqual(self.bot.deleted, [(7, sent.message_id)])
        self.assertIsNone(await self.state.db.get_last_list_message(7))

        # Nothing stored: no-op, unless the caller passes a fallback message id.
        self.assertFalse(await self.state.clear_list_message(7))
        self.assertTrue(await self.state.clear_list_message(7, 321))
        self.assertEqual(
            self.bot.deleted, [(7, sent.message_id), (7, 321)]
        )
        self.assertIsNone(await self.state.db.get_last_list_message(7))

    async def test_clear_list_message_keeps_newer_stored_list(self) -> None:
        # The user taps an older list message after a newer one replaced it.
        newer = await self.state.send_list_message(7, "قائمة جديدة")
        assert newer is not None
        self.assertTrue(await self.state.clear_list_message(7, 321))
        self.assertEqual(self.bot.deleted, [(7, 321)])
        self.assertEqual(await self.state.db.get_last_list_message(7), newer.message_id)

    async def test_notify_admins_keyboard_replaces_previous(self) -> None:
        await self.state.notify_admins(
            "وصلت حلقة جديدة. اختر لها مسلسل:", reply_markup="kb", replace_previous=True
        )
        first_id = self.bot.next_id
        await self.state.notify_admins(
            "وصلت حلقة جديدة. اختر لها مسلسل:", reply_markup="kb", replace_previous=True
        )
        self.assertEqual(self.bot.deleted, [(99, first_id)])
        # Plain text notifications never replace anything.
        await self.state.notify_admins("نص عادي")
        self.assertEqual(len(self.bot.sent), 3)
        self.assertEqual(self.bot.deleted, [(99, first_id)])


class ListMessageDbTest(unittest.IsolatedAsyncioTestCase):
    async def test_persists_across_connections(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        path = str(Path(tmp.name) / "list.db")
        db = Database(path)
        await db.connect()
        await db.set_last_list_message(5, 42)
        await db.close()

        db = Database(path)
        await db.connect()
        self.assertEqual(await db.get_last_list_message(5), 42)
        await db.clear_last_list_message(5, 41)
        self.assertEqual(await db.get_last_list_message(5), 42)
        await db.clear_last_list_message(5, 42)
        self.assertIsNone(await db.get_last_list_message(5))
        await db.close()
        tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
