import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from aiogram import Bot

from app.db import Database
from app.gate import AllowAllGate
from app.handlers.support import (
    PendingSupportDraft,
    PendingSupportReply,
    admin_reply_prompt,
    admin_support_list,
    admin_support_notification,
    build_support_router,
    support_prompt_keyboard,
    support_reply_cancel_keyboard,
)
from app.handlers.user import SUPPORT_BUTTON_TEXT, _series_keyboard
from app.main import ADMIN_COMMANDS
from app.state import AppState

KHARTOUM = ZoneInfo("Africa/Khartoum")


def _row(support_id: int = 7, **overrides) -> dict:
    row = {
        "id": support_id,
        "user_id": 555,
        "username": "ahmed",
        "first_name": "أحمد",
        "text": "الحلقة ما تشتغل",
        "created_at": "2026-12-24T10:00:00+00:00",
        "replied": 0,
    }
    row.update(overrides)
    return row


class SupportKeyboardTest(unittest.TestCase):
    def test_support_button_is_in_main_menu_next_to_series(self) -> None:
        keyboard = _series_keyboard(
            [{"id": 2, "title": "حب اسود"}, {"id": 3, "title": "سكرة الحب"}]
        )
        rows = keyboard.inline_keyboard
        self.assertEqual([b.text for b in rows[0]], ["🎬 حب اسود", "🎬 سكرة الحب"])
        self.assertEqual([b.callback_data for b in rows[0]], ["series:2", "series:3"])
        self.assertEqual([b.text for b in rows[1]], [SUPPORT_BUTTON_TEXT])
        self.assertEqual(rows[1][0].callback_data, "support:new")

    def test_single_series_keeps_support_in_its_own_row(self) -> None:
        keyboard = _series_keyboard([{"id": 5, "title": "مسلسل"}])
        rows = keyboard.inline_keyboard
        self.assertEqual([b.callback_data for b in rows[0]], ["series:5"])
        self.assertEqual([b.callback_data for b in rows[1]], ["support:new"])

    def test_prompt_and_cancel_buttons(self) -> None:
        prompt = support_prompt_keyboard()
        self.assertEqual(prompt.inline_keyboard[0][0].text, "🔙 رجوع")
        self.assertEqual(prompt.inline_keyboard[0][0].callback_data, "support:cancel")
        cancel = support_reply_cancel_keyboard()
        self.assertEqual(
            cancel.inline_keyboard[0][0].callback_data, "support_reply_cancel"
        )


class SupportAdminMessagesTest(unittest.TestCase):
    def test_notification_has_text_name_id_and_reply_button(self) -> None:
        text, keyboard = admin_support_notification(_row(), KHARTOUM)
        self.assertIn("رسالة دعم جديدة", text)
        self.assertIn("أحمد", text)
        self.assertIn("@ahmed", text)
        self.assertIn("555", text)
        self.assertIn("الحلقة ما تشتغل", text)
        self.assertIn("12:00", text)
        button = keyboard.inline_keyboard[0][0]
        self.assertEqual(button.text, "✍ رد")
        self.assertEqual(button.callback_data, "support_reply:7")

    def test_notification_escapes_html(self) -> None:
        text, _ = admin_support_notification(_row(text="<b>x</b>"), KHARTOUM)
        self.assertIn("&lt;b&gt;x&lt;/b&gt;", text)
        self.assertNotIn("<b>x</b>", text)

    def test_reply_prompt_and_list(self) -> None:
        prompt = admin_reply_prompt(_row())
        self.assertIn("#7", prompt)
        self.assertIn("أحمد", prompt)
        text, keyboard = admin_support_list(
            [_row(), _row(9, first_name="", username="")], KHARTOUM
        )
        self.assertIn("رسائل الدعم الجديدة (2)", text)
        self.assertEqual(
            [row[0].callback_data for row in keyboard.inline_keyboard],
            ["support_reply:7", "support_reply:9"],
        )


class SupportFiltersTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.state = AppState(
            settings=SimpleNamespace(admin_ids=(99,), tz=KHARTOUM),
            db=Database(":memory:"),
            bot=Bot(token="123456:TEST_TOKEN_abcdefghijklmnopqrstuvwxyz"),
            gate=AllowAllGate(),
        )

    def _message(self, user_id: int, text: str):
        return SimpleNamespace(
            from_user=SimpleNamespace(id=user_id),
            text=text,
            chat=SimpleNamespace(id=user_id, type="private"),
        )

    async def test_pending_support_draft_filter(self) -> None:
        flt = PendingSupportDraft(self.state)
        msg = self._message(555, "ما تشتغل الحلقة")
        self.assertFalse(await flt(msg))
        self.state.pending_support[555] = 1.0
        self.assertTrue(await flt(msg))
        self.assertTrue(
            await flt(msg, event_from_user=SimpleNamespace(id=555), bot=None)
        )
        self.assertFalse(await flt(self._message(555, "/start")))
        self.assertFalse(await flt(self._message(555, "#s2e59 720")))

    async def test_pending_support_reply_filter(self) -> None:
        flt = PendingSupportReply(self.state)
        msg = self._message(99, "الرد")
        self.assertFalse(await flt(msg))
        self.state.pending_support_reply[99] = (7, 1.0)
        self.assertTrue(await flt(msg))
        self.assertTrue(
            await flt(msg, event_from_user=SimpleNamespace(id=99), bot=None)
        )
        self.assertFalse(await flt(self._message(99, "/support")))
        self.assertFalse(await flt(self._message(99, "#s2e59 720")))


class SupportDbTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(str(Path(self.tmp.name) / "support.db"))
        await self.db.connect()

    async def asyncTearDown(self) -> None:
        await self.db.close()
        self.tmp.cleanup()

    async def test_support_message_roundtrip(self) -> None:
        message_id = await self.db.add_support_message(
            555, "ahmed", "أحمد", "الحلقة ما تشتغل"
        )
        self.assertGreater(message_id, 0)
        row = await self.db.get_support_message(message_id)
        assert row is not None
        self.assertEqual(row["user_id"], 555)
        self.assertEqual(row["username"], "ahmed")
        self.assertEqual(row["first_name"], "أحمد")
        self.assertEqual(row["text"], "الحلقة ما تشتغل")
        self.assertEqual(int(row["replied"]), 0)

        rows = await self.db.list_support_messages(unreplied_only=True)
        self.assertEqual([r["id"] for r in rows], [message_id])
        self.assertTrue(await self.db.mark_support_replied(message_id))
        self.assertEqual(await self.db.list_support_messages(unreplied_only=True), [])
        all_rows = await self.db.list_support_messages(unreplied_only=False)
        self.assertEqual(int(all_rows[0]["replied"]), 1)
        self.assertIsNone(await self.db.get_support_message(999999))


class SupportWiringTest(unittest.TestCase):
    def test_admin_commands_include_support(self) -> None:
        commands = {c.command for c in ADMIN_COMMANDS}
        self.assertIn("support", commands)

    def test_support_router_registers_handlers(self) -> None:
        settings = SimpleNamespace(admin_ids=(99,), tz=KHARTOUM)
        state = AppState(
            settings=settings,
            db=Database(":memory:"),
            bot=Bot(token="123456:TEST_TOKEN_abcdefghijklmnopqrstuvwxyz"),
            gate=AllowAllGate(),
        )
        router = build_support_router(state)
        names = {handler.callback.__name__ for handler in router.message.handlers}
        self.assertIn("user_support_message", names)
        self.assertIn("admin_support_reply", names)
        self.assertIn("cmd_support", names)
        cb_names = {
            handler.callback.__name__ for handler in router.callback_query.handlers
        }
        self.assertIn("cb_support_new", cb_names)
        self.assertIn("cb_support_reply", cb_names)
