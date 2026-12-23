from __future__ import annotations

import asyncio
import html
import logging

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

log = logging.getLogger(__name__)


async def notify_subscribers(state, series: dict, episode: dict) -> None:
    """Tell everyone following the series that a new episode is up."""
    subscribers = await state.db.list_subscribers(int(series["id"]))
    if not subscribers:
        return
    episode_number = episode["episode_number"]
    text = (
        f"🔔 حلقة جديدة من «{html.escape(str(series['title']))}»: "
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
    # Pace the broadcast and serialize it so concurrent uploads cannot race on
    # each user's list message or trip Telegram's flood limit.
    async with state.notify_lock:
        for user_id in subscribers:
            sent = await state.send_list_message(user_id, text, reply_markup=keyboard)
            if sent is None:
                log.info("notify failed user=%s series=%s", user_id, series["id"])
            await asyncio.sleep(0.05)
