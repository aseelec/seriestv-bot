from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardMarkup, LinkPreviewOptions

from .config import Settings
from .db import Database
from .gate import AllowAllGate, DeliveryGate

log = logging.getLogger(__name__)


@dataclass
class AppState:
    settings: Settings
    db: Database
    bot: Bot
    gate: DeliveryGate = field(default_factory=AllowAllGate)

    # Admin DM flows kept in memory (small, short-lived).
    pending_add: dict[int, dict[str, Any]] = field(default_factory=dict)
    pending_channel: dict[int, float] = field(default_factory=dict)

    # Simple double-click guard: (user_id, episode_id) -> monotonic time.
    recent_deliveries: dict[tuple[int, int], float] = field(default_factory=dict)

    _tasks: list[asyncio.Task] = field(default_factory=list)

    async def get_channel_id(self) -> int | None:
        saved = await self.db.get_setting("channel_id")
        if saved:
            try:
                return int(saved)
            except ValueError:
                pass
        return self.settings.default_channel_id

    async def notify_admins(
        self,
        text: str,
        reply_markup: InlineKeyboardMarkup | None = None,
    ) -> None:
        for admin_id in self.settings.admin_ids:
            try:
                await self.bot.send_message(
                    admin_id,
                    text,
                    reply_markup=reply_markup,
                    link_preview_options=LinkPreviewOptions(is_disabled=True),
                )
            except TelegramAPIError as exc:
                log.warning("failed to notify admin %s: %s", admin_id, exc)

    def track_task(self, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._tasks.append(task)

        def _done(t: asyncio.Task) -> None:
            if t in self._tasks:
                self._tasks.remove(t)

        task.add_done_callback(_done)
        return task

    async def shutdown_tasks(self) -> None:
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
