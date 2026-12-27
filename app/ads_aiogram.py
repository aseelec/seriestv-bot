"""aiogram 3 delivery adapter: builds the keyboard, sends one protected message."""

from __future__ import annotations

import logging
from typing import Optional

from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from .ads_core import (
    CAPTION_LIMIT,
    Ad,
    AdRequester,
    MemoryCooldown,
    _strip_tags,
)

log = logging.getLogger("ads")


class AiogramAds:
    def __init__(self, requester: AdRequester, store=None) -> None:
        self.requester = requester
        self.store = store or MemoryCooldown(
            requester.cfg.min_gap_seconds, requester.cfg.max_ads_per_day
        )

    async def maybe_show_ad(self, bot, chat_id: int, user) -> Optional[Ad]:
        """Send at most one ad message. Returns the Ad if it went out."""
        user_id = int(user.id)
        if not await self.store.allowed(user_id):
            return None

        ad = await self.requester.request(
            user_id,
            bool(getattr(user, "is_premium", False)),
            getattr(user, "first_name", None),
        )
        if ad is None:
            return None
        if not await self._send(bot, chat_id, ad):
            return None

        await self.store.mark(user_id)
        return ad

    async def _send(self, bot, chat_id: int, ad: Ad) -> bool:
        rows = [
            [InlineKeyboardButton(text=t[:64], url=u)]
            for t, u in ad.buttons
            if t and u
        ]
        keyboard = InlineKeyboardMarkup(inline_keyboard=rows) if rows else None
        caption = ad.text[:CAPTION_LIMIT]

        if ad.image_url:
            try:
                await bot.send_photo(
                    chat_id,
                    photo=ad.image_url,
                    caption=caption,
                    parse_mode=ad.parse_mode,
                    reply_markup=keyboard,
                    protect_content=True,          # never forwardable
                )
                return True
            except TelegramAPIError as exc:
                log.warning("%s: photo send failed (%s), trying text", ad.network, exc)
            except Exception as exc:  # noqa: BLE001 - bad image URL, Telegram side
                log.warning("%s: photo send error (%s), trying text", ad.network, exc)

        try:
            await bot.send_message(
                chat_id,
                ad.text[:4096],
                parse_mode=ad.parse_mode,
                reply_markup=keyboard,
                protect_content=True,
            )
            return True
        except TelegramAPIError as exc:
            try:
                await bot.send_message(
                    chat_id,
                    _strip_tags(ad.text)[:4096],
                    reply_markup=keyboard,
                    protect_content=True,
                )
                return True
            except TelegramAPIError as exc2:
                log.warning("%s: text send failed too: %s", ad.network, exc2)
                return False
        except Exception as exc:  # noqa: BLE001
            log.warning("%s: send error: %s", ad.network, exc)
            return False
