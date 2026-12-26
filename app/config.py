from __future__ import annotations

import os
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


def _parse_admin_ids(raw: str) -> tuple[int, ...]:
    ids: list[int] = []
    for part in raw.replace(" ", ",").split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            value = int(part)
            if value not in ids:
                ids.append(value)
    return tuple(ids)


def _parse_optional_int(raw: str) -> int | None:
    raw = raw.strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


@dataclass(frozen=True)
class Settings:
    bot_token: str
    default_channel_id: int | None
    admin_ids: tuple[int, ...]
    database_path: str
    episode_ttl_days: int
    cleanup_hour: int
    cleanup_minute: int
    timezone: str
    bot_mode: str
    webhook_base_url: str
    webhook_path: str
    webhook_secret: str
    port: int
    log_level: str
    database_url: str = ""
    ad_gate: bool = False

    @classmethod
    def from_env(cls) -> "Settings":
        mode = os.getenv("BOT_MODE", "polling").strip().lower()
        if mode not in ("polling", "webhook"):
            mode = "polling"
        webhook_path = os.getenv("WEBHOOK_PATH", "/telegram/webhook").strip() or "/telegram/webhook"
        if not webhook_path.startswith("/"):
            webhook_path = "/" + webhook_path
        return cls(
            bot_token=os.getenv("BOT_TOKEN", "").strip(),
            default_channel_id=_parse_optional_int(os.getenv("CHANNEL_ID", "")),
            admin_ids=_parse_admin_ids(os.getenv("ADMIN_IDs", "")),
            database_path=os.getenv("DATABASE_PATH", "data/seriestv.db").strip() or "data/seriestv.db",
            episode_ttl_days=max(1, _env_int("EPISODE_TTL_DAYS", 7)),
            cleanup_hour=min(23, max(0, _env_int("CLEANUP_HOUR", 3))),
            cleanup_minute=min(59, max(0, _env_int("CLEANUP_MINUTE", 0))),
            timezone=os.getenv("TIMEZONE", "Africa/Khartoum").strip() or "Africa/Khartoum",
            bot_mode=mode,
            webhook_base_url=os.getenv("WEBHOOK_BASE_URL", "").strip().rstrip("/"),
            webhook_path=webhook_path,
            webhook_secret=os.getenv("WEBHOOK_SECRET", "").strip(),
            port=_env_int("PORT", 8000),
            log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper() or "INFO",
            database_url=os.getenv("DATABASE_URL", "").strip(),
            ad_gate=_env_bool("AD_GATE", False),
        )

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)
