from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardMarkup, LinkPreviewOptions, Message

from .config import Settings
from .db import Database
from .gate import AllowAllGate, DeliveryGate

log = logging.getLogger(__name__)

NO_PREVIEW = LinkPreviewOptions(is_disabled=True)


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

    async def send_list_message(
        self,
        chat_id: int,
        text: str,
        reply_markup: InlineKeyboardMarkup | None = None,
    ) -> Message | None:
        """Send a list / buttons message, replacing this chat's previous one."""
        try:
            sent = await self.bot.send_message(
                chat_id,
                text,
                reply_markup=reply_markup,
                link_preview_options=NO_PREVIEW,
            )
        except TelegramAPIError as exc:
            log.warning("failed to send list message to %s: %s", chat_id, exc)
            return None
        await self.adopt_list_message(chat_id, sent.message_id)
        return sent

    async def adopt_list_message(self, chat_id: int, message_id: int) -> None:
        """Make message_id the chat's current list message and delete the old one."""
        previous_id = await self.db.get_last_list_message(chat_id)
        if previous_id is not None and int(previous_id) != int(message_id):
            await self.delete_list_message(chat_id, int(previous_id))
        await self.db.set_last_list_message(chat_id, int(message_id))

    async def delete_list_message(self, chat_id: int, message_id: int) -> bool:
        """Delete one old list message; never fail the flow if Telegram refuses."""
        try:
            await self.bot.delete_message(chat_id=chat_id, message_id=message_id)
            return True
        except TelegramAPIError as exc:
            log.info(
                "could not delete list message chat=%s id=%s: %s",
                chat_id,
                message_id,
                exc,
            )
            return False

    async def clear_list_message(
        self, chat_id: int, fallback_message_id: int | None = None
    ) -> bool:
        """Delete the chat's list / buttons message and forget it.

        Used after an episode is delivered: the user goes back with /start, so
        the old list message with episode buttons should not stay around.
        """
        message_id = await self.db.get_last_list_message(chat_id)
        if message_id is None:
            message_id = fallback_message_id
        if message_id is None:
            return False
        deleted = await self.delete_list_message(chat_id, int(message_id))
        await self.db.clear_last_list_message(chat_id, int(message_id))
        return deleted

    async def notify_admins(
        self,
        text: str,
        reply_markup: InlineKeyboardMarkup | None = None,
        *,
        replace_previous: bool = False,
    ) -> None:
        for admin_id in self.settings.admin_ids:
            if replace_previous and reply_markup is not None:
                await self.send_list_message(admin_id, text, reply_markup=reply_markup)
                continue
            try:
                await self.bot.send_message(
                    admin_id,
                    text,
                    reply_markup=reply_markup,
                    link_preview_options=NO_PREVIEW,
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
