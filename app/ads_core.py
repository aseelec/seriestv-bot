"""Core of the ad integration for @Seriestv_Facebook_bot.

Framework-neutral: HTTP clients for the two networks, the Ad object, the slot
rule (Adexium first, Adsun only as fallback) and the in-memory cooldown.

The aiogram adapter lives in ads_aiogram.py and only handles delivery.

Sources (read 27 Dec 2026):
  Adsun   https://adsun.io/documentation/publisher/telegram-bot
  Adexium https://docs.adexium.io/publisher/bot-integration
"""

from __future__ import annotations

import asyncio
import html as _html
import json
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Optional, Protocol

import aiohttp

log = logging.getLogger("ads")

CAPTION_LIMIT = 1024   # Telegram photo caption limit

# Summary of the last call to the Adexium bid endpoint, so /stats and the logs
# can show exactly what came back (status, size, verdict, time).
_LAST_HTTP: dict[str, object] = {}


def _note(verdict: str) -> None:
    _LAST_HTTP["verdict"] = verdict


def last_adexium_response() -> str:
    """One line about the most recent Adexium call, or "" when none yet."""
    if not _LAST_HTTP:
        return ""
    return (
        f"HTTP {_LAST_HTTP.get('status')} · {_LAST_HTTP.get('bytes')} بايت · "
        f"{_LAST_HTTP.get('verdict', '—')} · {_LAST_HTTP.get('at', '')}"
    )


# --------------------------------------------------------------------------- #
# Config. Everything comes from environment variables (Render -> Environment).
# --------------------------------------------------------------------------- #
class AdsConfig:
    def __init__(
        self,
        adsun_token: Optional[str] = None,
        adsun_block_id: str = "50615",
        adexium_wid: str = "c702ba13-0592-4e00-bc10-4488f41856a0",
        language: str = "ar",
        timeout: float = 3.0,
        min_gap_seconds: int = 0,
        max_ads_per_day: int = 0,
        adsun_url: Optional[str] = None,
        adexium_url: Optional[str] = None,
    ) -> None:
        self.adsun_token = adsun_token if adsun_token is not None else os.environ.get("ADSUN_TOKEN", "")
        self.adsun_block_id = os.environ.get("ADSUN_BLOCK_ID", adsun_block_id)
        self.adexium_wid = os.environ.get("ADEXIUM_WID", adexium_wid)
        self.language = os.environ.get("ADS_LANGUAGE", language)
        self.timeout = float(os.environ.get("ADS_TIMEOUT", timeout))
        # 0 = no gap between ads and no daily cap (set the env vars to bring them back).
        self.min_gap_seconds = int(os.environ.get("ADS_MIN_GAP_SECONDS", min_gap_seconds))
        self.max_ads_per_day = int(os.environ.get("ADS_MAX_PER_DAY", max_ads_per_day))
        self.adsun_url = os.environ.get("ADSUN_API_URL", adsun_url or "https://api.adsun.io/advbot")
        self.adexium_url = os.environ.get(
            "ADEXIUM_API_URL", adexium_url or "https://bid.tgads.live/bot-request"
        )


@dataclass
class Ad:
    network: str                    # "adsun" | "adexium"
    text: str
    parse_mode: Optional[str]       # "HTML" for both: every text is escaped
    image_url: Optional[str] = None
    buttons: list[tuple[str, str]] = field(default_factory=list)
    click_url: str = ""


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
_SINGLE_QUOTED_ATTR = re.compile(r"(\w+)='([^']*)'")


def _normalise_html(text: str) -> str:
    """Adsun sends href='...' inside text_html; Telegram's HTML parser wants
    double quotes. Re-quote attributes so parse_mode=HTML does not choke."""
    return _SINGLE_QUOTED_ATTR.sub(lambda m: f'{m.group(1)}="{m.group(2)}"', text)


def _strip_tags(text: str) -> str:
    """Plain-text fallback if Telegram refuses the HTML entities."""
    return (
        re.sub(r"<[^>]+>", "", text)
        .replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", '"')
    )


# --------------------------------------------------------------------------- #
# Network clients. Each returns an Ad or None. None means "no ad, carry on".
# --------------------------------------------------------------------------- #
async def fetch_adsun(
    session: aiohttp.ClientSession,
    cfg: AdsConfig,
    user_id: int,
) -> Optional[Ad]:
    """GET https://api.adsun.io/advbot - 200 = ad, 204 = no ad right now."""
    if not cfg.adsun_token:
        log.warning("adsun: ADSUN_TOKEN is not set, skipping")
        return None

    params = {
        "tgid": str(user_id),
        "blockid": str(cfg.adsun_block_id),
        "token": cfg.adsun_token,
    }
    if cfg.language:
        params["language"] = cfg.language

    try:
        async with session.get(
            cfg.adsun_url,
            params=params,
            timeout=aiohttp.ClientTimeout(total=cfg.timeout),
        ) as resp:
            if resp.status == 204:
                log.info("adsun: no ad (204)")
                return None
            if resp.status != 200:
                log.warning("adsun: HTTP %s", resp.status)
                return None
            data = await resp.json(content_type=None)
    except asyncio.TimeoutError:
        log.warning("adsun: timeout after %.1fs", cfg.timeout)
        return None
    except aiohttp.ClientError as exc:
        log.warning("adsun: request failed: %s", exc)
        return None
    except ValueError:
        log.warning("adsun: response was not JSON")
        return None

    if not isinstance(data, dict):
        log.warning("adsun: unexpected payload type")
        return None

    text = _normalise_html(str(data.get("text_html") or "")).strip()
    click_url = str(data.get("click_url") or "")
    if not text or not click_url:
        log.warning("adsun: incomplete ad payload, skipped")
        return None

    buttons: list[tuple[str, str]] = []
    if data.get("button_name"):
        buttons.append((str(data["button_name"]), click_url))
    if data.get("button_reward_name") and data.get("reward_url"):
        buttons.append((str(data["button_reward_name"]), str(data["reward_url"])))

    return Ad(
        network="adsun",
        text=text,
        parse_mode="HTML",
        image_url=(str(data["image_url"]) if data.get("image_url") else None),
        buttons=buttons,
        click_url=click_url,
    )


async def fetch_adexium(
    session: aiohttp.ClientSession,
    cfg: AdsConfig,
    user_id: int,
    is_premium: bool = False,
    first_name: Optional[str] = None,
) -> Optional[Ad]:
    """POST https://bid.tgads.live/bot-request - [ad] = ad, [] = no ad, 404 = unknown wid.

    No API key is involved: this endpoint is keyed by the placement id (wid).
    The axk_... keys in the Adexium docs are for the stats/developer API.
    """
    payload: dict = {
        "wid": cfg.adexium_wid,
        "telegramId": str(user_id),
        "isPremium": bool(is_premium),
    }
    if cfg.language:
        payload["language"] = cfg.language
    if first_name:
        payload["firstName"] = str(first_name)[:64]

    try:
        async with session.post(
            cfg.adexium_url,
            json=payload,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            timeout=aiohttp.ClientTimeout(total=cfg.timeout),
        ) as resp:
            raw_body = await resp.read()
            _LAST_HTTP.clear()
            _LAST_HTTP.update(
                status=int(resp.status),
                bytes=len(raw_body),
                verdict="—",
                at=datetime.now(timezone.utc).strftime("%H:%M:%S"),
            )
            log.info("adexium: http=%s bytes=%d", resp.status, len(raw_body))
            if resp.status == 404:
                _note("wid غير معروف (404)")
                log.error("adexium: unknown wid (404) - check ADEXIUM_WID")
                return None
            if resp.status != 200:
                _note(f"HTTP {resp.status}")
                log.warning(
                    "adexium: HTTP %s body=%s",
                    resp.status,
                    raw_body[:200].decode("utf-8", "replace"),
                )
                return None
            try:
                data = json.loads(raw_body.decode("utf-8", "replace") or "null")
            except ValueError:
                _note("الرد ليس JSON")
                log.warning("adexium: response was not JSON")
                return None
    except asyncio.TimeoutError:
        _note("مهلة")
        log.warning("adexium: timeout after %.1fs", cfg.timeout)
        return None
    except aiohttp.ClientError as exc:
        _note(f"خطأ اتصال: {exc}"[:120])
        log.warning("adexium: request failed: %s", exc)
        return None

    if not isinstance(data, list) or not data:
        _note("بدون إعلان (قائمة فاضية)")
        log.info("adexium: no ad (empty list)")
        return None

    item = data[0] if isinstance(data[0], dict) else {}
    # The bot's default parse mode is HTML, so escape the plain text here: this
    # keeps the ad from breaking the message and sends exactly what they gave.
    text = _html.escape(str(item.get("text") or "")).strip()
    click_url = str(item.get("clickUrl") or "")
    if not text or not click_url:
        _note("إعلان ناقص")
        log.warning("adexium: incomplete ad payload, skipped")
        return None

    _note("إعلان")
    return Ad(
        network="adexium",
        text=text,
        parse_mode="HTML",
        image_url=(str(item["image"]) if item.get("image") else None),
        buttons=[(_html.escape(str(item.get("buttonText") or "Go!")), click_url)],
        click_url=click_url,
    )


# --------------------------------------------------------------------------- #
# Cooldown: per-user gap + optional daily cap, kept in process memory.
# Both default to 0 = off; set the env vars to turn them back on.
# --------------------------------------------------------------------------- #
class CooldownStore(Protocol):
    async def allowed(self, user_id: int) -> bool: ...
    async def mark(self, user_id: int) -> None: ...


class MemoryCooldown:
    """Per-user gap + optional daily cap (0 = off), kept in process memory."""

    def __init__(self, min_gap_seconds: int = 0, max_ads_per_day: int = 0) -> None:
        self.min_gap_seconds = min_gap_seconds
        self.max_ads_per_day = max_ads_per_day
        self._last_shown: dict[int, float] = {}
        self._day_count: dict[int, tuple[str, int]] = {}

    async def allowed(self, user_id: int) -> bool:
        if self.min_gap_seconds > 0:
            now = asyncio.get_running_loop().time()
            last = self._last_shown.get(user_id)
            if last is not None and now - last < self.min_gap_seconds:
                return False
        if self.max_ads_per_day <= 0:
            return True
        today = date.today().isoformat()
        day, count = self._day_count.get(user_id, (today, 0))
        if day != today:
            count = 0
        return count < self.max_ads_per_day

    async def mark(self, user_id: int) -> None:
        self._last_shown[user_id] = asyncio.get_running_loop().time()
        today = date.today().isoformat()
        day, count = self._day_count.get(user_id, (today, 0))
        self._day_count[user_id] = (today, count + 1 if day == today else 1)


# --------------------------------------------------------------------------- #
# The slot rule: one ad per message, one network per ad.
# --------------------------------------------------------------------------- #
class AdRequester:
    """Always ask Adexium first for each eligible message.

    Adsun is queried once only when Adexium returns no usable ad. The caller
    receives at most one ad, from one network, or None.
    """

    def __init__(self, cfg: AdsConfig, session: aiohttp.ClientSession) -> None:
        self.cfg = cfg
        self.session = session

    async def _one(
        self, network: str, user_id: int, is_premium: bool, first_name: Optional[str]
    ) -> Optional[Ad]:
        if network == "adsun":
            return await fetch_adsun(self.session, self.cfg, user_id)
        return await fetch_adexium(self.session, self.cfg, user_id, is_premium, first_name)

    async def request(
        self,
        user_id: int,
        is_premium: bool = False,
        first_name: Optional[str] = None,
    ) -> Optional[Ad]:
        ad = await self._one("adexium", user_id, is_premium, first_name)
        if ad is None:
            ad = await self._one("adsun", user_id, is_premium, first_name)
        return ad
