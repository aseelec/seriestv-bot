from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

from .db import utcnow
from .state import AppState

log = logging.getLogger(__name__)

FAR_FUTURE = "2099-12-31T00:00:00+00:00"


async def cleanup_expired(state: AppState) -> dict[str, int]:
    """Auto-delete is disabled (owner, 30 Dec 2026): episodes are kept forever.

    Instead of deleting due episodes, push every episode's expiry far into the
    future so nothing disappears from the lists.
    """
    try:
        await state.db._run(
            "UPDATE episodes SET expires_at = ? WHERE expires_at < ?",
            (FAR_FUTURE, FAR_FUTURE),
        )
    except Exception:
        log.exception("extending episode expiry failed")

    pending_removed = await state.db.cleanup_old_pending_media(days=7)
    return {"deleted": 0, "removed_from_channel": 0, "pending_removed": pending_removed}


async def scheduler_loop(state: AppState) -> None:
    """Run the daily upkeep at CLEANUP_HOUR:CLEANUP_MINUTE local time."""
    tz = state.settings.tz
    try:
        await cleanup_expired(state)
    except Exception:
        log.exception("startup expiry extend failed")
    while True:
        now = datetime.now(tz)
        target = now.replace(
            hour=state.settings.cleanup_hour,
            minute=state.settings.cleanup_minute,
            second=0,
            microsecond=0,
        )
        if target <= now:
            target += timedelta(days=1)
        await asyncio.sleep(max(1.0, (target - now).total_seconds()))
        try:
            await cleanup_expired(state)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("daily cleanup failed")
