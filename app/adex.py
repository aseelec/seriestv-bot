"""The bot's ad slot.

One ad per delivered episode, from one network: Adexium is asked first and
Adsun is the fallback only when Adexium returns no usable ad. Nothing is sent
when neither has an ad, and the episode delivery never waits on this.

All keys and ids come from Render's Environment Variables; none live here.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Optional

import aiohttp

from .ads_aiogram import AiogramAds
from .ads_core import Ad, AdRequester, AdsConfig

log = logging.getLogger("ads")

_session: Optional[aiohttp.ClientSession] = None
_service: Optional[AiogramAds] = None


def _service() -> AiogramAds:
    global _session, _service
    if _service is None:
        _session = aiohttp.ClientSession()
        _service = AiogramAds(AdRequester(AdsConfig(), _session))
    return _service


async def show_ad(state, user) -> Optional[Ad]:
    """Offer one ad to this user. Never raises: a dead ad network is not a
    reason to lose the episode."""
    try:
        return await _service().maybe_show_ad(state.bot, int(user.id), user)
    except Exception:  # noqa: BLE001
        log.exception("ad slot failed")
        return None


async def send_adex_ad(
    state,
    user_id: int,
    language: str = "ar",
    is_premium: bool = False,
    first_name: str = "",
):
    """Kept for the delivery path already in place: same call site, new slot."""
    user = SimpleNamespace(id=user_id, is_premium=is_premium, first_name=first_name)
    return await show_ad(state, user)


async def close() -> None:
    global _session
    if _session is not None:
        await _session.close()
        _session = None
