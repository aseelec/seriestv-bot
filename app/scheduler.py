from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

from aiogram.exceptions import TelegramAPIError

from .db import utcnow
from .state import AppState

log = logging.getLogger(__name__)


async def cleanup_expired(state: AppState) -> dict[str, int]:
    """Delete episodes past their TTL from the storage channel and hide them."""
    now = utcnow()
    due = await state.db.due_episodes(now)
    deleted = 0
    removed_from_channel = 0

    for episode in due:
        from_channel = False
        try:
            await state.bot.delete_message(
                chat_id=int(episode["source_chat_id"]),
                message_id=int(episode["source_message_id"]),
            )
            from_channel = True
            removed_from_channel += 1
        except TelegramAPIError as exc:
            log.info(
                "could not delete message %s in %s: %s",
                episode["source_message_id"],
                episode["source_chat_id"],
                exc,
            )
        await state.db.mark_episode_deleted(int(episode["id"]), from_channel)
        deleted += 1

    pending_removed = await state.db.cleanup_old_pending_media(days=7)
    if deleted:
        log.info("cleanup removed %s episodes (%s from channel)", deleted, removed_from_channel)

    return {
        "deleted": deleted,
        "removed_from_channel": removed_from_channel,
        "pending_removed": pending_removed,
    }


async def scheduler_loop(state: AppState) -> None:
    """Run the cleanup once a day at CLEANUP_HOUR:CLEANUP_MINUTE local time."""
    tz = state.settings.tz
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
