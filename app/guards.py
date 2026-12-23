from __future__ import annotations

from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject

PRIVATE_CHAT_TYPE = "private"


def chat_type_of(event: Any) -> str | None:
    """Return the chat type an event belongs to, when it has one.

    A message carries its chat directly; a button tap carries the chat on the
    message the buttons sit on (or none, when that message is gone).
    """
    chat = getattr(event, "chat", None)
    if chat is not None:
        return getattr(chat, "type", None)
    message = getattr(event, "message", None)
    if message is not None:
        chat = getattr(message, "chat", None)
        if chat is not None:
            return getattr(chat, "type", None)
    return None


def is_private_event(event: Any) -> bool:
    return chat_type_of(event) == PRIVATE_CHAT_TYPE


class PrivateChatsOnly(BaseMiddleware):
    """Drop group, supergroup and channel messages and button taps silently."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if not is_private_event(event):
            return None
        return await handler(event, data)
