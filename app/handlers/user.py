from __future__ import annotations

import html
import logging
import time

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    LinkPreviewOptions,
    Message,
)

from .. import adflow
from ..delivery import deliver_episode
from ..state import AppState
from ..utils import chunk

log = logging.getLogger(__name__)
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)

# كم حلقة تطلع في الصفحة الواحدة، وكم زر في الصف (حلقة واحدة في كل صف).
PAGE_SIZE = 20
BUTTONS_PER_ROW = 1


async def _safe_answer(
    callback: CallbackQuery, text: str | None = None, *, show_alert: bool = False
) -> None:
    """Answer a button tap; a stale or already-answered tap must never abort the flow."""
    try:
        await callback.answer(text, show_alert=show_alert)
    except TelegramAPIError as exc:
        log.info("callback answer failed: %s", exc)


async def _safe_reply(message: Message, text: str) -> None:
    """Reply to the tapped message without failing when the user blocked the bot."""
    try:
        await message.answer(text, link_preview_options=NO_PREVIEW)
    except TelegramAPIError as exc:
        log.info("could not reply to chat %s: %s", message.chat.id, exc)

# نص الترحيب الذي اختاره همام لرسالة /start — يُستخدم حرفياً.
WELCOME_TEXT = (
    "🎬 أهلاً وسهلاً بك في منصة SeriesTV على تيليجرام 🧡\n\n"
    "- كيف تشاهد؟ - \n"
    "1️⃣ اختر المسلسل من القائمة\n"
    "2️⃣ اختر الحلقة التي تريدها\n"
    "3️⃣ استلم الحلقة فوراً\n\n"
    "📌 حلقات جديدة يومياً، فما تخلي ولا لحظة تفوتك\n\n"
    "اختر المسلسل الآن 👇"
)

WELCOME_EMPTY = WELCOME_TEXT + "\n\n⏳ ما في مسلسلات متاحة حالياً، تابعنا قريباً ✨"


SUPPORT_BUTTON_TEXT = "📞 تواصل مع الدعم"

AD_BUTTON_TEXT = "▶️ شاهد إعلان وتصلك الحلقة تلقائيًا"

MORE_BUTTON_TEXT = "⬅️ المزيد"


def _series_keyboard(series: list[dict]) -> InlineKeyboardMarkup:
    buttons = [
        InlineKeyboardButton(text=f"🎬 {item['title']}", callback_data=f"series:{item['id']}")
        for item in series
    ]
    rows = chunk(buttons, 2)
    rows.append(
        [InlineKeyboardButton(text=SUPPORT_BUTTON_TEXT, callback_data="support:new")]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _quality_screen(episode: dict, qualities: list[dict]) -> tuple[str, InlineKeyboardMarkup]:
    """Quality picker shown only when an episode has more than one quality."""
    title = html.escape(str(episode.get("series_title") or ""))
    number = episode["episode_number"]
    text = f"🎬 {title}\n\n📺 الحلقة {number} — اختر الجودة 👇"
    quality_buttons = [
        InlineKeyboardButton(text=str(item["quality"]), callback_data=f"q:{item['id']}")
        for item in qualities
    ]
    rows = chunk(quality_buttons, 3)
    rows.append(
        [
            InlineKeyboardButton(
                text="🔙 رجوع", callback_data=f"series:{episode['series_id']}"
            ),
            InlineKeyboardButton(text="🏠 الرئيسية", callback_data="menu"),
        ]
    )
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


def _ad_gate_screen(episode: dict, token: str) -> tuple[str, InlineKeyboardMarkup]:
    """The screen that stands between a user and the episode while ads are on."""
    title = html.escape(str(episode.get("series_title") or ""))
    number = episode["episode_number"]
    quality = str(episode.get("quality") or "").strip()
    quality_line = f"\n🎞 <b>الجودة: {html.escape(quality)}</b>" if quality else ""
    text = (
        f"🎬 <b>{title}</b>\n\n"
        f"📺 الحلقة <b>{number}</b>"
        f"{quality_line}\n\n"
        "<blockquote>📢 شاهد إعلان قصير في الأسفل وستصلك الحلقة على الفور</blockquote>"
    )
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=AD_BUTTON_TEXT, url=adflow.ad_link(token)
                )
            ]
        ]
    )
    return text, keyboard


async def _series_screen(
    state: AppState, user_id: int, series: dict, page: int = 0
) -> tuple[str, InlineKeyboardMarkup]:
    """Build the series screen: the newest episodes first, one per row, twenty
    per page, with «المزيد» for the next page of older episodes and the notify +
    home buttons underneath."""
    series_id = int(series["id"])
    choices = await state.db.list_episode_numbers(series_id)
    # الأحدث أولًا: الصفحة الأولى تعرض آخر الحلقات، و«المزيد» تنزل للأقدم.
    choices = sorted(choices, key=lambda item: int(item["episode_number"]), reverse=True)
    title = html.escape(series["title"])
    subscribed = await state.db.is_subscribed(user_id, series_id)
    notify_label = "🔔 تابع الجديد" if not subscribed else "🔕 إلغاء المتابعة"

    total = len(choices)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    start = page * PAGE_SIZE
    shown = choices[start : start + PAGE_SIZE]

    # نص شاشة اختيار الحلقة الذي وافق عليه همام — يُستخدم حرفياً.
    header = f"🎬 {title}\n\n📺 اختر الحلقة التي تريد مشاهدتها 👇"
    if not choices:
        text = header + "\n\n📭 ما في حلقات متاحة حالياً. تابعنا قريباً ✨"
        rows: list[list[InlineKeyboardButton]] = []
    else:
        text = header
        if pages > 1:
            text += f"\n\n📄 صفحة {page + 1} من {pages}"
        episode_buttons: list[InlineKeyboardButton] = []
        for choice in shown:
            label = f"الحلقة {choice['episode_number']}"
            episode_buttons.append(
                InlineKeyboardButton(
                    text=label, callback_data=f"ep:{choice['episode']['id']}"
                )
            )
        rows = chunk(episode_buttons, BUTTONS_PER_ROW)
        if start + PAGE_SIZE < total:
            rows.append(
                [
                    InlineKeyboardButton(
                        text=MORE_BUTTON_TEXT,
                        callback_data=f"series:{series_id}:{page + 1}",
                    )
                ]
            )

    rows.append(
        [
            InlineKeyboardButton(text=notify_label, callback_data=f"notify:{series_id}"),
            InlineKeyboardButton(text="🏠 الرئيسية", callback_data="menu"),
        ]
    )
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def _show_list_screen(
    state: AppState,
    callback: CallbackQuery,
    text: str,
    keyboard: InlineKeyboardMarkup | None,
    photo: str | None = None,
) -> None:
    """Turn the message the user tapped into the next screen, in place.

    A photo screen keeps its single message: editing the media and caption swaps
    the picture and the buttons without deleting anything, so the chat does not
    fill up with old screens. Only when the shape cannot be edited (no banner to
    show on a photo screen) is the message replaced.
    """
    message = callback.message
    if not isinstance(message, Message):
        return
    chat_id = message.chat.id

    if photo:
        try:
            await message.edit_media(
                InputMediaPhoto(media=photo, caption=text),
                reply_markup=keyboard,
            )
        except TelegramBadRequest as exc:
            reason = str(exc).lower()
            if "message is not modified" in reason:
                pass
            else:
                log.info("edit_media failed chat=%s: %s", chat_id, exc)
                await message.answer_photo(photo, caption=text, reply_markup=keyboard)
                await state.delete_list_message(chat_id, message.message_id)
                return
        except TelegramAPIError as exc:
            log.info("edit_media failed chat=%s: %s", chat_id, exc)
            await message.answer_photo(photo, caption=text, reply_markup=keyboard)
            await state.delete_list_message(chat_id, message.message_id)
            return
        await state.adopt_list_message(chat_id, message.message_id)
        return

    if message.photo:
        # A photo message cannot become plain text: replace it once.
        await message.answer(text, reply_markup=keyboard, link_preview_options=NO_PREVIEW)
        await state.delete_list_message(chat_id, message.message_id)
        return

    try:
        await message.edit_text(
            text,
            reply_markup=keyboard,
            link_preview_options=NO_PREVIEW,
        )
    except TelegramBadRequest as exc:
        reason = str(exc).lower()
        if "message is not modified" in reason:
            pass
        else:
            log.info("edit_text failed chat=%s: %s", chat_id, exc)
            await message.answer(text, reply_markup=keyboard, link_preview_options=NO_PREVIEW)
            await state.delete_list_message(chat_id, message.message_id)
            return
    except TelegramAPIError as exc:
        log.info("edit_text failed chat=%s: %s", chat_id, exc)
        await message.answer(text, reply_markup=keyboard, link_preview_options=NO_PREVIEW)
        await state.delete_list_message(chat_id, message.message_id)
        return
    await state.adopt_list_message(chat_id, message.message_id)


def build_user_router(state: AppState) -> Router:
    router = Router(name="user")
    router.message.filter(F.chat.type == "private")

    async def start_photo() -> str | None:
        try:
            return await state.db.get_setting("start_photo") or None
        except Exception:  # noqa: BLE001 - a banner never blocks /start
            return None

    async def series_poster(series_id: int) -> str | None:
        try:
            return await state.db.get_setting(f"poster:{series_id}") or None
        except Exception:  # noqa: BLE001
            return None

    async def send_series_list(message: Message, *, welcome: bool = False) -> None:
        series = await state.db.list_series(active_only=True)
        if not series:
            await state.send_list_message(
                message.chat.id,
                WELCOME_EMPTY if welcome else "ما في مسلسلات متاحة حالياً. جرّب بعدين.",
            )
            return
        photo = await start_photo() if welcome else None
        await state.send_list_message(
            message.chat.id,
            WELCOME_TEXT if welcome else "اختر مسلسل 👇",
            reply_markup=_series_keyboard(series),
            photo=photo,
        )

    async def send_ad_gate(
        message: Message, user_id: int, episode: dict, screen_msg_id: int | None = None
    ) -> None:
        """Offer the rewarded ad instead of the episode, and drop the quality screen
        the user just tapped."""
        token = await adflow.create_token(
            state, user_id, int(episode["id"]), screen_msg_id=None
        )
        text, keyboard = _ad_gate_screen(episode, token)
        try:
            sent = await message.answer(
                text, reply_markup=keyboard, link_preview_options=NO_PREVIEW
            )
        except TelegramAPIError as exc:
            log.info("could not send ad gate to chat %s: %s", message.chat.id, exc)
            return
        try:
            await adflow.set_gate_message(state, token, sent.message_id)
        except Exception:  # noqa: BLE001 - cleanup is best effort
            log.info("could not remember ad gate message for token")
        if screen_msg_id:
            try:
                await state.bot.delete_message(chat_id=message.chat.id, message_id=int(screen_msg_id))
            except Exception:  # noqa: BLE001 - already gone is fine
                pass

    async def deliver_from_callback(callback: CallbackQuery, episode: dict) -> None:
        if callback.from_user is None or not isinstance(callback.message, Message):
            await _safe_answer(callback)
            return
        user_id = callback.from_user.id
        key = (user_id, int(episode["id"]))
        now = time.monotonic()
        if now - state.recent_deliveries.get(key, -999.0) < 4.0:
            await _safe_answer(callback, "جاري الإرسال...")
            return
        state.recent_deliveries[key] = now
        if len(state.recent_deliveries) > 5000:
            state.recent_deliveries.clear()

        if state.settings.ad_gate:
            # Ads are on: the episode waits behind a rewarded ad, and the Mini
            # App's one-time token comes back to /ad/done or /ad/skip.
            await _safe_answer(callback)
            await send_ad_gate(
                callback.message, user_id, episode, screen_msg_id=callback.message.message_id
            )
            return

        await _safe_answer(callback)
        try:
            result = await deliver_episode(state, user_id, episode)
        except Exception:  # noqa: BLE001 - never leave the tap without a reply
            log.exception(
                "delivery crashed user=%s episode=%s", user_id, episode.get("id")
            )
            await _safe_reply(callback.message, "ما قدرنا نرسل الحلقة الحين. جرّب مرة ثانية.")
            return
        if result.ok:
            # نص رسالة ما بعد الحلقة الذي اختاره همام — حرفيًا في رسالة واحدة.
            await _safe_reply(callback.message, "🍿 مشاهدة ممتعة!\n\nاضغط /start إذا أردت الرجوع للقائمة الرئيسية")
            try:
                import asyncio

                from .. import adex

                asyncio.create_task(
                    adex.send_adex_ad(
                        state,
                        user_id=callback.from_user.id,
                        language=(callback.from_user.language_code or "ar"),
                        is_premium=bool(getattr(callback.from_user, "is_premium", False)),
                        first_name=(callback.from_user.first_name or ""),
                    )
                )
            except Exception:  # noqa: BLE001
                pass

            # المستخدم راح يرجع بـ/start: امسح رسالة قائمة الحلقات (الأزرار).
            await state.clear_list_message(user_id, callback.message.message_id)
        elif result.reason in ("expired", "missing"):
            await _safe_reply(callback.message, "انتهت صلاحية هذي الحلقة أو انحذفت. اختر حلقة ثانية.")
        else:
            await _safe_reply(callback.message, "ما قدرنا نرسل الحلقة الحين. جرّب مرة ثانية.")

    @router.message(CommandStart())
    async def cmd_start(message: Message) -> None:
        user = message.from_user
        if user is not None:
            await state.db.upsert_user(user.id, user.username, user.first_name)
        await send_series_list(message, welcome=True)

    @router.callback_query(F.data == "menu")
    async def cb_menu(callback: CallbackQuery) -> None:
        await _safe_answer(callback)
        if not isinstance(callback.message, Message):
            return
        series = await state.db.list_series(active_only=True)
        if not series:
            await _show_list_screen(state, callback, WELCOME_EMPTY, None)
            return
        await _show_list_screen(
            state,
            callback,
            WELCOME_TEXT,
            _series_keyboard(series),
            photo=await start_photo(),
        )

    @router.callback_query(F.data.startswith("series:"))
    async def cb_series(callback: CallbackQuery) -> None:
        if not isinstance(callback.message, Message) or callback.from_user is None:
            await _safe_answer(callback)
            return
        parts = (callback.data or "").split(":")
        try:
            series_id = int(parts[1])
            page = int(parts[2]) if len(parts) > 2 else 0
        except (IndexError, ValueError):
            await _safe_answer(callback)
            return

        series = await state.db.get_series(series_id)
        if not series or not series["is_active"]:
            await _safe_answer(callback, "المسلسل غير متاح", show_alert=True)
            return

        text, keyboard = await _series_screen(state, callback.from_user.id, series, page)
        await _safe_answer(callback)
        await _show_list_screen(
            state, callback, text, keyboard, photo=await series_poster(series_id)
        )

    @router.callback_query(F.data.startswith("notify:"))
    async def cb_notify(callback: CallbackQuery) -> None:
        if not isinstance(callback.message, Message) or callback.from_user is None:
            await _safe_answer(callback)
            return
        try:
            series_id = int((callback.data or "").split(":", 1)[1])
        except (IndexError, ValueError):
            await _safe_answer(callback)
            return

        series = await state.db.get_series(series_id)
        if not series or not series["is_active"]:
            await _safe_answer(callback, "المسلسل غير متاح", show_alert=True)
            return

        subscribed = await state.db.toggle_subscription(callback.from_user.id, series_id)
        await _safe_answer(callback,
            "🔔 تم تفعيل إشعارات الحلقات الجديدة"
            if subscribed
            else "🔕 تم إلغاء إشعارات هذا المسلسل"
        )
        text, keyboard = await _series_screen(state, callback.from_user.id, series)
        await _show_list_screen(
            state, callback, text, keyboard, photo=await series_poster(series_id)
        )

    @router.callback_query(F.data.startswith("ep:"))
    async def cb_episode(callback: CallbackQuery) -> None:
        if not isinstance(callback.message, Message) or callback.from_user is None:
            await _safe_answer(callback)
            return
        try:
            episode_id = int((callback.data or "").split(":", 1)[1])
        except (IndexError, ValueError):
            await _safe_answer(callback)
            return

        episode = await state.db.get_episode(episode_id)
        if (
            episode is None
            or episode["deleted_at"] is not None
            or not episode.get("series_active", 1)
        ):
            await _safe_answer(callback, "الحلقة غير متاحة", show_alert=True)
            return

        qualities = await state.db.list_active_qualities(
            int(episode["series_id"]), int(episode["episode_number"])
        )
        if not qualities:
            await _safe_answer(callback, "الحلقة غير متاحة", show_alert=True)
            return

        if len(qualities) > 1:
            await _safe_answer(callback)
            text, keyboard = _quality_screen(episode, qualities)
            await _show_list_screen(
                state,
                callback,
                text,
                keyboard,
                photo=await series_poster(int(episode["series_id"])),
            )
            return

        await deliver_from_callback(callback, qualities[0])

    @router.callback_query(F.data.startswith("q:"))
    async def cb_quality(callback: CallbackQuery) -> None:
        if not isinstance(callback.message, Message) or callback.from_user is None:
            await _safe_answer(callback)
            return
        try:
            episode_id = int((callback.data or "").split(":", 1)[1])
        except (IndexError, ValueError):
            await _safe_answer(callback)
            return

        episode = await state.db.get_episode(episode_id)
        if (
            episode is None
            or episode["deleted_at"] is not None
            or not episode.get("series_active", 1)
        ):
            await _safe_answer(callback, "الحلقة غير متاحة", show_alert=True)
            return

        await deliver_from_callback(callback, episode)

    return router
