from __future__ import annotations

import logging
from dataclasses import dataclass

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import BufferedInputFile, InputFile

from .gate import DeliveryRequest
from .state import AppState
from .db import parse_iso, utcnow

log = logging.getLogger(__name__)

# Custom cover photos are stored as Telegram photo file_ids. send_video's
# `thumbnail` field only accepts an uploaded InputFile (a bare file_id string
# fails validation), so the photo is downloaded once and cached in memory.
_THUMBNAIL_CACHE: dict[str, bytes] = {}
_THUMBNAIL_CACHE_LIMIT = 512


def episode_caption(episode_number: int) -> str:
    """Caption sent with the episode instead of the channel post caption."""
    return f"تفضل الحلقة {episode_number} 🌹"


@dataclass(frozen=True)
class DeliveryResult:
    ok: bool
    reason: str
    detail: str = ""


async def _thumbnail_input(state: AppState, file_id: str) -> InputFile | None:
    """Download a custom thumbnail (cached) and wrap it as an uploadable file."""
    data = _THUMBNAIL_CACHE.get(file_id)
    if data is None:
        try:
            buffer = await state.bot.download(file_id)
            data = buffer.read() if buffer is not None else b""
        except Exception as exc:  # noqa: BLE001 - thumbnail must never block delivery
            log.warning("could not download thumbnail: %s", exc)
            return None
        if not data:
            return None
        if len(_THUMBNAIL_CACHE) >= _THUMBNAIL_CACHE_LIMIT:
            _THUMBNAIL_CACHE.clear()
        _THUMBNAIL_CACHE[file_id] = data
    return BufferedInputFile(data, filename="thumbnail.jpg")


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
            thumb_input = await _thumbnail_input(state, str(episode["thumbnail"]))
            if thumb_input is not None:
                kwargs["thumbnail"] = thumb_input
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
        thumb_input = await _thumbnail_input(state, str(thumbnail))
        if thumb_input is not None:
            try:
                await state.bot.send_video(
                    chat_id=user_id,
                    video=video_file_id,
                    caption=caption,
                    thumbnail=thumb_input,
                )
                await state.db.record_delivery(user_id, int(episode["id"]))
                return DeliveryResult(True, "sent")
            except Exception as exc:  # noqa: BLE001 - fall back to copy_message below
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
            except Exception as fallback_exc:  # noqa: BLE001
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
