from __future__ import annotations

import time
from typing import Any

from aiogram import BaseMiddleware, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
)

from .delivery import deliver_episode

WY_JOIN_URL = "https://t.me/wyayai?start=ref_7368691536"

GATE_TEXT_1 = (
    "الحلقة مقفولة 🔒\n\n"
    "اضغط \"انضم للبوت\" في الأسفل 👇 وستصلك الحلقة فورًا ✅"
)
JOIN_BUTTON = "انضم للبوت"
GATE_TEXT_2 = "بعد انضمامك، تحقق من الزر أدناه لتصلك الحلقة"
VERIFY_BUTTON = "تحقق من انضمامي"
TOO_SOON = "ما لقينا انضمامك - اضغط زر انضم للبوت وتحقق مرة ثانية"
WAIT_SECONDS = 15.0
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)


def _gate_key() -> str:
    return "wyay_gate"


def _verified_key(user_id: int) -> str:
    return f"wyv:{int(user_id)}"


async def gate_enabled(state: Any) -> bool:
    try:
        return (await state.db.get_setting(_gate_key())) == "1"
    except Exception:  # noqa: BLE001
        return False


async def is_verified(state: Any, user_id: int) -> bool:
    try:
        return (await state.db.get_setting(_verified_key(user_id))) == "1"
    except Exception:  # noqa: BLE001
        return False


async def mark_verified(state: Any, user_id: int) -> None:
    await state.db.set_setting(_verified_key(user_id), "1")


_started: dict[int, float] = {}
_gate_messages: dict[int, tuple[int, int, int]] = {}


def _join_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=JOIN_BUTTON, url=WY_JOIN_URL)]]
    )


def _verify_keyboard(episode_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=VERIFY_BUTTON, callback_data=f"wyok:{int(episode_id)}"
                )
            ]
        ]
    )


async def show_gate(state: Any, user_id: int, message: Message, episode_id: int) -> None:
    _started[int(user_id)] = time.monotonic()
    first = await message.answer(
        GATE_TEXT_1, reply_markup=_join_keyboard(), link_preview_options=NO_PREVIEW
    )
    second = await message.answer(
        GATE_TEXT_2, reply_markup=_verify_keyboard(episode_id), link_preview_options=NO_PREVIEW
    )
    try:
        _gate_messages[int(user_id)] = (
            int(first.chat.id),
            int(first.message_id),
            int(second.message_id),
        )
    except Exception:  # noqa: BLE001
        pass


class WyGateMiddleware(BaseMiddleware):
    """Stops episode delivery for users who have not passed the join gate yet."""

    def __init__(self, state: Any) -> None:
        self.state = state

    async def __call__(self, handler, event, data):  # noqa: D401, ANN001
        if isinstance(event, CallbackQuery) and event.data and event.from_user is not None:
            payload = event.data
            if payload.startswith(("ep:", "q:")):
                try:
                    episode_id = int(payload.split(":", 1)[1])
                except ValueError:
                    return await handler(event, data)
                try:
                    is_admin = event.from_user.id in self.state.settings.admin_ids
                    blocked = await gate_enabled(self.state) and (
                        is_admin or not await is_verified(self.state, event.from_user.id)
                    )
                except Exception:  # noqa: BLE001
                    blocked = False
                if blocked:
                    episode = await self.state.db.get_episode(episode_id)
                    if episode is not None:
                        if payload.startswith("ep:"):
                            qualities = await self.state.db.list_active_qualities(
                                int(episode["series_id"]), int(episode["episode_number"])
                            )
                            if len(qualities) > 1:
                                return await handler(event, data)
                        try:
                            await event.answer()
                        except Exception:  # noqa: BLE001
                            pass
                        if isinstance(event.message, Message):
                            await show_gate(
                                self.state, event.from_user.id, event.message, episode_id
                            )
                        return
        return await handler(event, data)


async def _delete_gate_messages(state: Any, user_id: int) -> None:
    saved = _gate_messages.pop(int(user_id), None)
    if not saved:
        return
    chat_id, first_id, second_id = saved
    for message_id in (first_id, second_id):
        try:
            await state.bot.delete_message(chat_id=chat_id, message_id=message_id)
        except TelegramAPIError:
            pass


def build_wy_gate_router(state: Any) -> Router:
    router = Router(name="wy_gate")

    @router.message(F.text.startswith("/gate"))
    async def cmd_gate(message: Message) -> None:
        if message.from_user is None or message.from_user.id not in state.settings.admin_ids:
            return
        parts = (message.text or "").split()
        arg = parts[1].lower() if len(parts) > 1 else ""
        if arg == "on":
            await state.db.set_setting(_gate_key(), "1")
            await message.answer("شرط الانضمام شغال ✅")
        elif arg == "off":
            await state.db.set_setting(_gate_key(), "0")
            await message.answer("شرط الانضمام متوقف")
        else:
            await message.answer("استعمل /gate on أو /gate off")

    @router.callback_query(F.data.startswith("wyok:"))
    async def cb_verify(callback: CallbackQuery) -> None:
        if callback.from_user is None or not isinstance(callback.message, Message):
            await callback.answer()
            return
        user_id = callback.from_user.id
        try:
            episode_id = int((callback.data or "").split(":", 1)[1])
        except (IndexError, ValueError):
            await callback.answer()
            return

        started = _started.get(int(user_id))
        if started is None or (time.monotonic() - started) < WAIT_SECONDS:
            try:
                await callback.answer(TOO_SOON, show_alert=True)
            except Exception:  # noqa: BLE001
                pass
            return

        try:
            await callback.answer("جاري إرسال الحلقة…")
        except Exception:  # noqa: BLE001
            pass

        if user_id not in state.settings.admin_ids:
            await mark_verified(state, user_id)

        episode = await state.db.get_episode(episode_id)
        if (
            episode is None
            or episode.get("deleted_at") is not None
            or not episode.get("series_active", 1)
        ):
            await callback.message.answer("الحلقة غير متاحة الحين.")
            return
        try:
            result = await deliver_episode(state, user_id, episode)
        except Exception:  # noqa: BLE001
            await callback.message.answer("ما قدرنا نرسل الحلقة الحين. جرّب مرة ثانية.")
            return
        if result.ok:
            await _delete_gate_messages(state, user_id)
            await callback.message.answer(
                "🍿 مشاهدة ممتعة!\n\nاضغط /start إذا أردت الرجوع للقائمة الرئيسية"
            )
        else:
            await callback.message.answer("ما قدرنا نرسل الحلقة الحين. جرّب مرة ثانية.")

    return router
