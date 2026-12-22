from __future__ import annotations

import html
import logging

from aiogram import Router
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from ..state import AppState
from ..utils import clean_caption, extract_media, parse_series_marker

log = logging.getLogger(__name__)


def build_channel_router(state: AppState) -> Router:
    router = Router(name="channel")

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
            if series is not None:
                if episode_number is None:
                    episode_number = await state.db.next_episode_number(series_id)
                ttl = state.settings.episode_ttl_days
                episode = await state.db.add_episode(
                    series_id=series_id,
                    episode_number=episode_number,
                    title=clean_caption(caption),
                    source_chat_id=message.chat.id,
                    source_message_id=message.message_id,
                    file_id=file_id,
                    media_type=media_type,
                    ttl_days=ttl,
                )
                await state.notify_admins(
                    f"وصلت حلقة جديدة: الحلقة {episode['episode_number']} من "
                    f"«{html.escape(series['title'])}» ✅",
                )
                return

        # No usable marker: remember the post and let an admin pick its series.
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

        rows = [
            [
                InlineKeyboardButton(
                    text=item["title"],
                    callback_data=f"assign:{pending_id}:{item['id']}",
                )
            ]
            for item in series_list[:20]
        ]
        await state.notify_admins(
            "وصلت حلقة جديدة في القناة. اختر لها مسلسل:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        )

    return router
