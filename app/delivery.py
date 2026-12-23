from __future__ import annotations

import logging
from dataclasses import dataclass

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest

from .gate import DeliveryRequest
from .state import AppState
from .db import parse_iso, utcnow

log = logging.getLogger(__name__)


def episode_caption(episode_number: int) -> str:
    """Caption sent with the episode instead of the channel post caption."""
    return f"تفضل الحلقة {episode_number} 🌹"


@dataclass(frozen=True)
class DeliveryResult:
    ok: bool
    reason: str
    detail: str = ""


async def _send_by_file_id(
    state: AppState, user_id: int, episode: dict, caption: str
) -> bool:
    """Fallback when the stored source message is gone but its file_id still works."""
    file_id = episode.get("file_id")
    if not file_id:
        return False
    media_type = str(episode.get("media_type") or "video")
    if media_type == "animation":
        await state.bot.send_animation(chat_id=user_id, animation=file_id, caption=caption)
    elif media_type == "document":
        await state.bot.send_document(chat_id=user_id, document=file_id, caption=caption)
    else:
        kwargs: dict = {"chat_id": user_id, "video": file_id, "caption": caption}
        if episode.get("thumbnail"):
            kwargs["thumbnail"] = episode["thumbnail"]
        await state.bot.send_video(**kwargs)
    return True


async def deliver_episode(state: AppState, user_id: int, episode: dict) -> DeliveryResult:
    """Send one episode to a user. The only path that sends video to users."""
    if episode.get("deleted_at") or parse_iso(episode["expires_at"]) <= utcnow():
        return DeliveryResult(False, "expired")

    allowed = await state.gate.allow(
        DeliveryRequest(user_id=user_id, episode_id=int(episode["id"]))
    )
    if not allowed:
        return DeliveryResult(False, "not_allowed")

    caption = episode_caption(int(episode["episode_number"]))

    # Custom cover photo from the admin: send by file_id with that thumbnail.
    thumbnail = episode.get("thumbnail")
    video_file_id = episode.get("file_id")
    if (
        thumbnail
        and video_file_id
        and str(episode.get("media_type") or "video") == "video"
    ):
        try:
            await state.bot.send_video(
                chat_id=user_id,
                video=video_file_id,
                caption=caption,
                thumbnail=thumbnail,
            )
            await state.db.record_delivery(user_id, int(episode["id"]))
            return DeliveryResult(True, "sent")
        except TelegramAPIError as exc:
            log.warning(
                "send_video with thumbnail failed user=%s episode=%s: %s",
                user_id,
                episode["id"],
                exc,
            )

    try:
        await state.bot.copy_message(
            chat_id=user_id,
            from_chat_id=int(episode["source_chat_id"]),
            message_id=int(episode["source_message_id"]),
            caption=caption,
        )
    except TelegramBadRequest as exc:
        text = str(exc).lower()
        if "message to copy not found" in text or "message_id_invalid" in text:
            # The source post was removed by hand. Try the stored file_id first
            # (for admin-chat uploads where the source message may be cleared).
            try:
                if await _send_by_file_id(state, user_id, episode, caption):
                    await state.db.record_delivery(user_id, int(episode["id"]))
                    return DeliveryResult(True, "sent")
            except TelegramAPIError as fallback_exc:
                log.warning(
                    "file_id fallback failed user=%s episode=%s: %s",
                    user_id,
                    episode["id"],
                    fallback_exc,
                )
            await state.db.mark_episode_deleted(int(episode["id"]), False)
            return DeliveryResult(False, "missing", str(exc))
        log.warning(
            "delivery failed user=%s episode=%s: %s",
            user_id,
            episode["id"],
            exc,
        )
        return DeliveryResult(False, "telegram_error", str(exc))
    except TelegramAPIError as exc:
        log.warning(
            "delivery failed user=%s episode=%s: %s",
            user_id,
            episode["id"],
            exc,
        )
        return DeliveryResult(False, "telegram_error", str(exc))

    await state.db.record_delivery(user_id, int(episode["id"]))
    return DeliveryResult(True, "sent")
