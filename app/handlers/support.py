from __future__ import annotations

import html
import logging
import time

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter, Command
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
)

from ..db import parse_iso
from ..state import AppState
from ..utils import parse_series_marker
from .admin import IsAdmin
from .user import _series_keyboard, _show_list_screen

log = logging.getLogger(__name__)
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)

# How long a pending support draft or admin reply stays open.
SUPPORT_SESSION_TTL = 600.0

SUPPORT_PROMPT_TEXT = (
    "📞 تواصل مع الدعم\n\n"
    "✍️ اكتب رسالتك في رسالة واحدة هنا، وراح توصل للإدارة ويردون عليك."
)
SUPPORT_SENT_TEXT = "✅ وصلت رسالتك للإدارة، وراح يردون عليك هنا."
SUPPORT_EXPIRED_TEXT = "انتهت جلسة الدعم — اضغط /start واختر «📞 تواصل مع الدعم» من جديد."
SUPPORT_REPLY_EXPIRED_TEXT = "انتهت جلسة الرد — اضغط ✍ رد على الرسالة من جديد."
SUPPORT_EMPTY_ADMIN_TEXT = "ما في رسائل دعم جديدة."


def support_prompt_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🔙 رجوع", callback_data="support:cancel")]
        ]
    )


def support_reply_cancel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="إلغاء", callback_data="support_reply_cancel")]
        ]
    )


def _user_label(row: dict) -> str:
    name = str(row.get("first_name") or "").strip()
    username = str(row.get("username") or "").strip()
    label = html.escape(name) if name else "مستخدم"
    if username:
        label += f" (@{html.escape(username)})"
    return label


def _local_time(row: dict, tz) -> str:
    raw = str(row.get("created_at") or "")
    try:
        return parse_iso(raw).astimezone(tz).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return raw


def _shorten(text: str, limit: int = 300) -> str:
    text = str(text or "")
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def admin_support_notification(row: dict, tz) -> tuple[str, InlineKeyboardMarkup]:
    text = (
        "📞 <b>رسالة دعم جديدة</b>\n\n"
        f"👤 {_user_label(row)}\n"
        f"🆔 <code>{int(row['user_id'])}</code>\n"
        f"🕒 {_local_time(row, tz)}\n\n"
        f"💬 {html.escape(str(row.get('text') or ''))}"
    )
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✍ رد", callback_data=f"support_reply:{int(row['id'])}"
                )
            ]
        ]
    )
    return text, keyboard


def admin_reply_prompt(row: dict) -> str:
    return (
        f"✍️ اكتب ردك على رسالة #{int(row['id'])} من {_user_label(row)} "
        f"(<code>{int(row['user_id'])}</code>) في رسالة واحدة الآن.\n\n"
        f"💬 رسالتهم:\n{html.escape(str(row.get('text') or ''))}"
    )


def admin_support_list(rows: list[dict], tz) -> tuple[str, InlineKeyboardMarkup]:
    blocks: list[str] = []
    buttons: list[list[InlineKeyboardButton]] = []
    for row in rows:
        blocks.append(
            f"<b>#{int(row['id'])}</b> — {_user_label(row)} — "
            f"<code>{int(row['user_id'])}</code> — {_local_time(row, tz)}\n"
            f"💬 {html.escape(_shorten(str(row.get('text') or '')))}"
        )
        buttons.append(
            [
                InlineKeyboardButton(
                    text=f"✍ رد على #{int(row['id'])}",
                    callback_data=f"support_reply:{int(row['id'])}",
                )
            ]
        )
    text = f"<b>📞 رسائل الدعم الجديدة ({len(rows)})</b>\n\n" + "\n\n".join(blocks)
    return text, InlineKeyboardMarkup(inline_keyboard=buttons)


class PendingSupportDraft(BaseFilter):
    # Matches a text from someone who tapped the support button.

    def __init__(self, state: AppState) -> None:
        self.state = state

    async def __call__(self, *args, **kwargs) -> bool:
        message = args[0] if args else kwargs.get("message")
        user = getattr(message, "from_user", None)
        if user is None or user.id not in self.state.pending_support:
            return False
        text = (getattr(message, "text", None) or "").strip()
        if not text or text.startswith("/"):
            return False
        series_id, episode_number = parse_series_marker(text)
        if series_id is not None and episode_number is not None:
            # Never swallow an admin episode tag (#s2e59) as a support message.
            return False
        return True


class PendingSupportReply(BaseFilter):
    # Matches a text from an admin who tapped «✍ رد».

    def __init__(self, state: AppState) -> None:
        self.state = state

    async def __call__(self, *args, **kwargs) -> bool:
        message = args[0] if args else kwargs.get("message")
        user = getattr(message, "from_user", None)
        if user is None or user.id not in self.state.pending_support_reply:
            return False
        text = (getattr(message, "text", None) or "").strip()
        if not text or text.startswith("/"):
            return False
        series_id, episode_number = parse_series_marker(text)
        if series_id is not None and episode_number is not None:
            return False
        return True


def build_support_router(state: AppState) -> Router:
    router = Router(name="support")

    async def _answer(
        callback: CallbackQuery, text: str | None = None, *, show_alert: bool = False
    ) -> None:
        try:
            await callback.answer(text, show_alert=show_alert)
        except TelegramAPIError as exc:
            log.info("support callback answer failed: %s", exc)

    async def _reply(message: Message, text: str) -> None:
        try:
            await message.answer(text, link_preview_options=NO_PREVIEW)
        except TelegramAPIError as exc:
            log.info("could not reply in support chat %s: %s", message.chat.id, exc)

    @router.message(
        F.text,
        ~F.text.startswith("/"),
        IsAdmin(state.settings.admin_ids),
        PendingSupportReply(state),
    )
    async def admin_support_reply(message: Message) -> None:
        admin = message.from_user
        if admin is None:
            return
        entry = state.pending_support_reply.pop(admin.id, None)
        if entry is None:
            return
        support_id, started = entry
        if time.monotonic() - started > SUPPORT_SESSION_TTL:
            await _reply(message, SUPPORT_REPLY_EXPIRED_TEXT)
            return
        row = await state.db.get_support_message(support_id)
        if row is None:
            await _reply(message, "الرسالة المطلوب الرد عليها ما عادت موجودة.")
            return
        reply_text = (message.text or "").strip()
        if not reply_text:
            return
        try:
            await state.bot.send_message(
                int(row["user_id"]),
                f"📬 <b>رد الدعم</b>\n\n{html.escape(reply_text)}",
                link_preview_options=NO_PREVIEW,
            )
        except TelegramAPIError as exc:
            log.info("support reply to user %s failed: %s", row["user_id"], exc)
            await _reply(message, "⚠️ ما قدرت أرسل الرد للمستخدم — يمكن حاظر البوت.")
            return
        await state.db.mark_support_replied(support_id)
        await _reply(message, f"✅ تم إرسال الرد إلى {_user_label(row)}.")

    @router.message(F.text, ~F.text.startswith("/"), PendingSupportDraft(state))
    async def user_support_message(message: Message) -> None:
        user = message.from_user
        if user is None:
            return
        started = state.pending_support.pop(user.id, None)
        if started is None:
            return
        if time.monotonic() - started > SUPPORT_SESSION_TTL:
            await _reply(message, SUPPORT_EXPIRED_TEXT)
            return
        text = (message.text or "").strip()
        if not text:
            return
        support_id = await state.db.add_support_message(
            user.id, user.username, user.first_name, text[:2000]
        )
        await _reply(message, SUPPORT_SENT_TEXT)
        await state.clear_list_message(user.id)
        row = await state.db.get_support_message(support_id)
        if row is None:
            return
        note, keyboard = admin_support_notification(row, state.settings.tz)
        await state.notify_admins(note, reply_markup=keyboard)

    @router.message(Command("support", "replies"), IsAdmin(state.settings.admin_ids))
    async def cmd_support(message: Message) -> None:
        rows = await state.db.list_support_messages(unreplied_only=True, limit=10)
        if not rows:
            await _reply(message, SUPPORT_EMPTY_ADMIN_TEXT)
            return
        text, keyboard = admin_support_list(rows, state.settings.tz)
        try:
            await message.answer(
                text, reply_markup=keyboard, link_preview_options=NO_PREVIEW
            )
        except TelegramAPIError as exc:
            log.info("could not send support list to admin: %s", exc)

    @router.callback_query(F.data == "support:new")
    async def cb_support_new(callback: CallbackQuery) -> None:
        if not isinstance(callback.message, Message) or callback.from_user is None:
            await _answer(callback)
            return
        state.pending_support[callback.from_user.id] = time.monotonic()
        await _answer(callback)
        await _show_list_screen(
            state, callback, SUPPORT_PROMPT_TEXT, support_prompt_keyboard()
        )

    @router.callback_query(F.data == "support:cancel")
    async def cb_support_cancel(callback: CallbackQuery) -> None:
        if callback.from_user is not None:
            state.pending_support.pop(callback.from_user.id, None)
        await _answer(callback, "تم الإلغاء")
        if not isinstance(callback.message, Message):
            return
        series = await state.db.list_series(active_only=True)
        if not series:
            await _show_list_screen(
                state, callback, "ما في مسلسلات متاحة حالياً. جرّب بعدين.", None
            )
            return
        await _show_list_screen(
            state, callback, "اختر مسلسل 👇", _series_keyboard(series)
        )

    @router.callback_query(
        F.data.startswith("support_reply:"), IsAdmin(state.settings.admin_ids)
    )
    async def cb_support_reply(callback: CallbackQuery) -> None:
        if callback.from_user is None or not isinstance(callback.message, Message):
            await _answer(callback)
            return
        try:
            support_id = int((callback.data or "").split(":", 1)[1])
        except (IndexError, ValueError):
            await _answer(callback)
            return
        row = await state.db.get_support_message(support_id)
        if row is None:
            await _answer(callback, "الرسالة غير موجودة", show_alert=True)
            return
        state.pending_support_reply[callback.from_user.id] = (
            support_id,
            time.monotonic(),
        )
        await _answer(callback)
        try:
            await callback.message.answer(
                admin_reply_prompt(row),
                reply_markup=support_reply_cancel_keyboard(),
                link_preview_options=NO_PREVIEW,
            )
        except TelegramAPIError as exc:
            log.info("could not send support reply prompt: %s", exc)

    @router.callback_query(
        F.data == "support_reply_cancel", IsAdmin(state.settings.admin_ids)
    )
    async def cb_support_reply_cancel(callback: CallbackQuery) -> None:
        if callback.from_user is not None:
            state.pending_support_reply.pop(callback.from_user.id, None)
        await _answer(callback, "تم الإلغاء")

    return router
