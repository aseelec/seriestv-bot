"""The bot's ad slot.

One ad per delivered episode, from one network: Adexium is asked first and
Adsun is the fallback only when Adexium returns no usable ad. Nothing is sent
when neither has an ad, and the episode delivery never waits on this.

All keys and ids come from Render's Environment Variables; none live here.
"""

from __future__ import annotations

import logging
import traceback
from types import SimpleNamespace
from typing import Optional

import aiohttp

from .ads_aiogram import AiogramAds
from .ads_core import Ad, AdRequester, AdsConfig, last_adexium_response

log = logging.getLogger("ads")

_session: Optional[aiohttp.ClientSession] = None
_slot: Optional[AiogramAds] = None


def _service() -> AiogramAds:
    """Build the slot once (and its HTTP session), then reuse it."""
    global _session, _slot
    if _slot is None:
        _session = aiohttp.ClientSession()
        _slot = AiogramAds(AdRequester(AdsConfig(), _session))
    return _slot


async def _bump(state, key: str, amount: int = 1) -> None:
    """Count one ad event in the settings table: shown / noad / fail."""
    try:
        current = await state.db.get_setting(key)
        value = int(current or 0) + amount
        await state.db.set_setting(key, str(value))
    except Exception:  # noqa: BLE001 - counting never blocks an ad
        log.exception("could not bump %s", key)


async def _record_error(state, exc: BaseException) -> None:
    """Keep the last error text so the stats query shows what broke."""
    try:
        brief = f"{type(exc).__name__}: {exc}"[:120]
        tail = traceback.format_exc().strip().splitlines()[-3:]
        await state.db.set_setting("adex_err", (brief + " | " + " / ".join(tail))[:400])
    except Exception:  # noqa: BLE001
        pass


async def show_ad(state, user) -> Optional[Ad]:
    """Offer one ad to this user. Never raises: a dead ad network is not a
    reason to lose the episode."""
    try:
        ad = await _service().maybe_show_ad(state.bot, int(user.id), user)
    except Exception as exc:  # noqa: BLE001
        log.exception("ad slot failed")
        await _bump(state, "adex_fail")
        await _record_error(state, exc)
        return None
    try:
        summary = last_adexium_response()
        if summary:
            await state.db.set_setting("adex_last", summary)
    except Exception:  # noqa: BLE001 - diagnostics never block an ad
        pass
    if ad is None:
        await _bump(state, "adex_noad")
    elif ad.network == "adsun":
        await _bump(state, "adsun_shown")
    else:
        await _bump(state, "adex_shown")
    return ad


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
