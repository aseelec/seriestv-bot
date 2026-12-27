from __future__ import annotations

import logging

import aiohttp
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

log = logging.getLogger(__name__)

WID = "c702ba13-0592-4e00-bc10-4488f41856a0"
ENDPOINTS = (
    "https://bid.tgads.live/bot-request",
    "https://bid.tgads.live/bid-request",
)


async def _bump(state, key: str) -> None:
    """عدّاد بسيط في جدول settings: adex_shown / adex_noad / adex_fail."""
    try:
        cur = await state.db.get_setting(key)
        await state.db.set_setting(key, str(int(cur or 0) + 1))
    except Exception:  # noqa: BLE001
        log.exception("adex counter bump failed key=%s", key)


def _pick_ad(data) -> dict | None:
    item = None
    if isinstance(data, list):
        item = data[0] if data else None
    elif isinstance(data, dict):
        item = data
    if not isinstance(item, dict):
        return None
    if item.get("image") and item.get("clickUrl"):
        return item
    return None


async def _fetch_ad(
    user_id: int, language: str, is_premium: bool, first_name: str
) -> dict | None:
    payload = {
        "wid": WID,
        "language": language or "ar",
        "isPremium": bool(is_premium),
        "firstName": first_name or "",
        "telegramId": int(user_id),
    }
    timeout = aiohttp.ClientTimeout(total=5)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            for url in ENDPOINTS:
                try:
                    async with session.post(url, json=payload) as resp:
                        if resp.status == 404:
                            continue
                        if resp.status != 200:
                            return None
                        data = await resp.json(content_type=None)
                        ad = _pick_ad(data)
                        log.info(
                            "adex reply url=%s user=%s ad=%s",
                            url,
                            user_id,
                            bool(ad),
                        )
                        return ad
                except Exception as exc:  # noqa: BLE001
                    log.info("adex request failed url=%s err=%s", url, exc)
    except Exception as exc:  # noqa: BLE001
        log.info("adex session failed: %s", exc)
    return None


async def send_adex_ad(
    state,
    *,
    user_id: int,
    language: str = "ar",
    is_premium: bool = False,
    first_name: str = "",
) -> None:
    ad = await _fetch_ad(user_id, language, is_premium, first_name)
    if not ad:
        await _bump(state, "adex_noad")
        return
    try:
        button = InlineKeyboardButton(
            text=str(ad.get("buttonText") or "المزيد"), url=str(ad["clickUrl"])
        )
        await state.bot.send_photo(
            chat_id=user_id,
            photo=str(ad["image"]),
            caption=str(ad.get("text") or ""),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[button]]),
        )
        log.info("adex ad shown user=%s", user_id)
        await _bump(state, "adex_shown")
    except Exception:  # noqa: BLE001
        log.exception("adex ad send failed user=%s", user_id)
        await _bump(state, "adex_fail")


async def send_adex_ad_by_id(state, user_id: int) -> None:
    first_name = ""
    try:
        chat = await state.bot.get_chat(user_id)
        first_name = getattr(chat, "first_name", "") or ""
    except Exception:  # noqa: BLE001
        pass
    await send_adex_ad(state, user_id=user_id, first_name=first_name)
