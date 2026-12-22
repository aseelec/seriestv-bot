from __future__ import annotations

import html
import time

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
)

from ..delivery import deliver_episode
from ..state import AppState
from ..utils import truncate

NO_PREVIEW = LinkPreviewOptions(is_disabled=True)


def _series_keyboard(series: list[dict]) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=item["title"], callback_data=f"series:{item['id']}")]
        for item in series
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_user_router(state: AppState) -> Router:
    router = Router(name="user")
    router.message.filter(F.chat.type == "private")

    async def send_series_list(message: Message) -> None:
        series = await state.db.list_series(active_only=True)
        if not series:
            await message.answer(
                "ما في مسلسلات متاحة حالياً. جرّب بعدين.",
                link_preview_options=NO_PREVIEW,
            )
            return
        await message.answer(
            "اختر مسلسل:",
            reply_markup=_series_keyboard(series),
            link_preview_options=NO_PREVIEW,
        )

    @router.message(CommandStart())
    async def cmd_start(message: Message) -> None:
        user = message.from_user
        if user is not None:
            await state.db.upsert_user(user.id, user.username, user.first_name)
        await send_series_list(message)

    @router.message(Command("catalog"))
    async def cmd_catalog(message: Message) -> None:
        user = message.from_user
        if user is not None:
            await state.db.upsert_user(user.id, user.username, user.first_name)
        await send_series_list(message)

    @router.callback_query(F.data == "menu")
    async def cb_menu(callback: CallbackQuery) -> None:
        await callback.answer()
        if not isinstance(callback.message, Message):
            return
        series = await state.db.list_series(active_only=True)
        if not series:
            await callback.message.edit_text(
                "ما في مسلسلات متاحة حالياً. جرّب بعدين.",
                reply_markup=None,
                link_preview_options=NO_PREVIEW,
            )
            return
        await callback.message.edit_text(
            "اختر مسلسل:",
            reply_markup=_series_keyboard(series),
            link_preview_options=NO_PREVIEW,
        )

    @router.callback_query(F.data.startswith("series:"))
    async def cb_series(callback: CallbackQuery) -> None:
        if not isinstance(callback.message, Message):
            await callback.answer()
            return
        try:
            series_id = int((callback.data or "").split(":", 1)[1])
        except (IndexError, ValueError):
            await callback.answer()
            return

        series = await state.db.get_series(series_id)
        if not series or not series["is_active"]:
            await callback.answer("المسلسل غير متاح", show_alert=True)
            return

        episodes = await state.db.list_episodes(series_id)
        title = html.escape(series["title"])

        if not episodes:
            text = f"<b>{title}</b>\nما في حلقات متاحة حالياً."
            keyboard = [[InlineKeyboardButton(text="رجوع", callback_data="menu")]]
        else:
            text = f"<b>{title}</b>"
            if series["description"]:
                text += "\n" + html.escape(series["description"])
            text += "\n\nاختر الحلقة:"
            rows: list[list[InlineKeyboardButton]] = []
            for episode in episodes:
                label = f"الحلقة {episode['episode_number']}"
                if episode["title"]:
                    label += f" — {truncate(episode['title'], 30)}"
                rows.append(
                    [
                        InlineKeyboardButton(
                            text=label, callback_data=f"ep:{episode['id']}"
                        )
                    ]
                )
            rows.append([InlineKeyboardButton(text="رجوع", callback_data="menu")])
            keyboard = rows

        await callback.answer()
        await callback.message.edit_text(
            text,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=keyboard),
            link_preview_options=NO_PREVIEW,
        )

    @router.callback_query(F.data.startswith("ep:"))
    async def cb_episode(callback: CallbackQuery) -> None:
        if not isinstance(callback.message, Message) or callback.from_user is None:
            await callback.answer()
            return
        try:
            episode_id = int((callback.data or "").split(":", 1)[1])
        except (IndexError, ValueError):
            await callback.answer()
            return

        user_id = callback.from_user.id
        now = time.monotonic()
        key = (user_id, episode_id)
        if now - state.recent_deliveries.get(key, -999.0) < 4.0:
            await callback.answer("جاري الإرسال...")
            return
        state.recent_deliveries[key] = now
        if len(state.recent_deliveries) > 5000:
            state.recent_deliveries.clear()

        episode = await state.db.get_episode(episode_id)
        if episode is None or episode["deleted_at"] is not None:
            await callback.answer("الحلقة غير متاحة", show_alert=True)
            return

        await callback.answer()
        result = await deliver_episode(state, user_id, episode)
        if result.ok:
            await callback.message.answer(
                f"تم إرسال الحلقة {episode['episode_number']} ✅",
                link_preview_options=NO_PREVIEW,
            )
        elif result.reason in ("expired", "missing"):
            await callback.message.answer(
                "انتهت صلاحية هذي الحلقة أو انحذفت. اختر حلقة ثانية.",
                link_preview_options=NO_PREVIEW,
            )
        else:
            await callback.message.answer(
                "ما قدرنا نرسل الحلقة الحين. جرّب مرة ثانية.",
                link_preview_options=NO_PREVIEW,
            )

    return router
