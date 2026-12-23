from __future__ import annotations

import asyncio
import html
import logging

from aiogram import Router
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from ..state import AppState
from ..utils import chunk, clean_caption, extract_media, parse_quality, parse_series_marker

log = logging.getLogger(__name__)


def build_channel_router(state: AppState) -> Router:
    router = Router(name="channel")

    async def notify_subscribers(series: dict, episode: dict) -> None:
        """Tell everyone following the series that a new episode is up."""
        subscribers = await state.db.list_subscribers(int(series["id"]))
        if not subscribers:
            return
        episode_number = episode["episode_number"]
        text = (
            f"🔔 حلقة جديدة من «{html.escape(series['title'])}»: "
            f"الحلقة {episode_number}"
        )
        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=f"▶️ الحلقة {episode_number}",
                        callback_data=f"ep:{episode['id']}",
                    )
                ]
            ]
        )
        # Pace the broadcast and serialize it so concurrent channel posts cannot
        # race on each user's list message or trip Telegram's flood limit.
        async with state.notify_lock:
            for user_id in subscribers:
                sent = await state.send_list_message(user_id, text, reply_markup=keyboard)
                if sent is None:
                    log.info("notify failed user=%s series=%s", user_id, series["id"])
                await asyncio.sleep(0.05)

    @router.channel_post()
    async def on_channel_post(message: Message) -> None:
        channel_id = await state.get_channel_id()
        if channel_id is None or message.chat.id != channel_id:
            return

        media = extract_media(message)
        if media is None:
            # Text-only channel posts are not episodes.
            return
        media_type, file_id = media
        caption = message.caption or ""

        series_id, episode_number = parse_series_marker(caption)
        if series_id is not None:
            series = await state.db.get_series(series_id)
            if series is None:
                series_list = await state.db.list_series(active_only=False)
                if series_list:
                    lines = "\n".join(
                        f"<code>{item['id']}</code>. {html.escape(item['title'])}"
                        for item in series_list
                    )
                else:
                    lines = "ما في مسلسلات بعد — أضف واحدًا بـ /addseries"
                marker = (
                    f"#s{series_id}e{episode_number}"
                    if episode_number is not None
                    else f"#s{series_id}"
                )
                await state.notify_admins(
                    f"وصلت حلقة بوسم <code>{marker}</code> لكن ما في مسلسل رقم "
                    f"<b>{series_id}</b>.\n"
                    f"المسلسلات الموجودة حاليًا:\n{lines}\n"
                    "أعد نشر الحلقة بالرقم الصحيح من القائمة، أو أضفها يدويًا بـ "
                    f"<code>/addep رقم_المسلسل {episode_number if episode_number is not None else 'رقم_الحلقة'}</code>."
                )
                return

            quality = parse_quality(caption)
            if episode_number is None:
                episode_number = await state.db.next_episode_number(series_id)
            existed_before = bool(
                await state.db.list_active_qualities(series_id, episode_number)
            )
            ttl = state.settings.episode_ttl_days
            episode = await state.db.add_episode(
                series_id=series_id,
                episode_number=episode_number,
                quality=quality,
                title=clean_caption(caption),
                source_chat_id=message.chat.id,
                source_message_id=message.message_id,
                file_id=file_id,
                media_type=media_type,
                ttl_days=ttl,
            )
            hidden_note = (
                "" if series["is_active"] else " (المسلسل مخفي: ما انبعت إشعار للمشتركين)"
            )
            await state.notify_admins(
                f"تمت إضافة الحلقة {episode['episode_number']} بجودة {quality}p لمسلسل "
                f"«{html.escape(series['title'])}» (ID <code>{series['id']}</code>) ✅{hidden_note}"
            )
            if series["is_active"] and not existed_before:
                state.track_task(notify_subscribers(series, episode))
            return

        # No marker at all: remember the post and let an admin pick its series.
        pending_id = await state.db.save_pending_media(
            chat_id=message.chat.id,
            message_id=message.message_id,
            file_id=file_id,
            media_type=media_type,
            caption=caption,
        )
        series_list = await state.db.list_series(active_only=True)
        if not series_list:
            await state.notify_admins(
                "وصل فيديو جديد في القناة لكن ما في مسلسلات. أضف مسلسل أولاً بـ /addseries"
            )
            return

        buttons = [
            InlineKeyboardButton(
                text=f"🎬 {item['title']}",
                callback_data=f"assign:{pending_id}:{item['id']}",
            )
            for item in series_list[:20]
        ]
        await state.notify_admins(
            "وصلت حلقة جديدة في القناة. اختر لها مسلسل:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=chunk(buttons, 2)),
            replace_previous=True,
        )

    return router
