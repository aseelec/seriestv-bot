from __future__ import annotations

import html
import logging
import re

from aiogram import Router
from aiogram.filters import BaseFilter
from aiogram.types import LinkPreviewOptions, Message

from ..notify import notify_subscribers
from ..state import AppState
from ..utils import (
    DEFAULT_QUALITY,
    clean_caption,
    extract_media,
    parse_quality,
    parse_series_marker,
)
from .admin import IsAdmin

log = logging.getLogger(__name__)
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)

_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_ALEF = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي"})
_INVISIBLE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
# Tatweel and vowel marks: forwarded titles are written «بـخـمـس_ارواح».
_STRETCH_RE = re.compile(r"[\u0640\u064b-\u0655\u0670]")
# Everything that is not a letter, digit or space, underscores included.
_PUNCT_RE = re.compile(r"[^\w\s]|_")
_EPISODE_PATTERNS = (
    re.compile(r"(?:الحلقة|حلقه|حلقة|حلق|حـ|ح)\s*[:\-]?\s*(\d{1,4})"),
    re.compile(r"\b(?:episode|ep|e)\s*[:\-]?\s*(\d{1,4})\b", re.IGNORECASE),
)
_QUALITY_TOKENS = {"1080", "720", "480"}


def _normalize(value: str | None) -> str:
    text = _INVISIBLE_RE.sub("", value or "")
    text = _STRETCH_RE.sub("", text)
    text = text.translate(_ARABIC_DIGITS).translate(_ALEF).lower()
    text = _PUNCT_RE.sub(" ", text)
    return " ".join(text.split())


def _episode_from_caption(normalized: str) -> int | None:
    for pattern in _EPISODE_PATTERNS:
        match = pattern.search(normalized)
        if match:
            return int(match.group(1))
    for match in re.finditer(r"\d{1,4}", normalized):
        token = match.group()
        value = int(token)
        if normalized[match.end() : match.end() + 1].lower() == "p":
            # A resolution marker ("576p"), never an episode number.
            continue
        if token in _QUALITY_TOKENS or 1900 <= value <= 2100:
            continue
        return value
    return None


class HasSeriesTag(BaseFilter):
    """Matches admin text messages carrying a full #s<series>e<episode> tag."""

    async def __call__(self, message: Message) -> bool:
        text = message.text or ""
        if not text or text.startswith("/"):
            return False
        series_id, episode_number = parse_series_marker(text)
        return series_id is not None and episode_number is not None


class AdminMediaFilter(BaseFilter):
    """Matches any admin video/document/animation sent to the bot's private chat."""

    def __init__(self, state: AppState) -> None:
        self.state = state

    async def __call__(self, message: Message) -> bool:
        user = message.from_user
        if user is None:
            return False
        if user.id in self.state.pending_channel:
            # /setchannel waits for a forwarded post; keep that flow untouched.
            return False
        return extract_media(message) is not None


def _series_lines(series_list: list[dict]) -> str:
    if not series_list:
        return "ما في مسلسلات بعد — أضف واحدًا بـ /addseries"
    return "\n".join(
        f"<code>{item['id']}</code>. {html.escape(str(item['title']))}"
        for item in series_list
    )


async def _resolve_target(
    state: AppState, caption: str
) -> tuple[dict | None, int | None, str, int | None]:
    """Work out (series, episode_number, quality, missing_series_id) from a caption."""
    quality = parse_quality(caption)
    series_id, episode_number = parse_series_marker(caption)
    if series_id is not None:
        series = await state.db.get_series(series_id)
        return series, episode_number, quality, (None if series else series_id)

    normalized = _normalize(caption)
    if not normalized:
        return None, None, quality, None

    best: dict | None = None
    best_len = 0
    for item in await state.db.list_series(active_only=False):
        title = _normalize(str(item["title"]))
        if title and title in normalized and len(title) > best_len:
            best = item
            best_len = len(title)
    if best is None:
        return None, None, quality, None
    return best, _episode_from_caption(normalized), quality, None


def build_admin_tag_router(state: AppState) -> Router:
    router = Router(name="admin_tags")
    router.message.filter(IsAdmin(state.settings.admin_ids))

    async def register_episode(
        message: Message,
        series: dict,
        episode_number: int,
        quality: str,
        title: str,
        file_id: str,
        media_type: str,
    ) -> None:
        existed_before = bool(
            await state.db.list_active_qualities(int(series["id"]), episode_number)
        )
        ttl = state.settings.episode_ttl_days
        episode = await state.db.add_episode(
            series_id=int(series["id"]),
            episode_number=episode_number,
            quality=quality,
            title=title,
            source_chat_id=message.chat.id,
            source_message_id=message.message_id,
            file_id=file_id,
            media_type=media_type,
            ttl_days=ttl,
        )
        hidden_note = (
            "" if series["is_active"] else " (المسلسل مخفي: ما انبعت إشعار للمشتركين)"
        )
        await message.answer(
            f"تمت إضافة الحلقة {episode['episode_number']} بجودة {quality}p من "
            f"«{html.escape(str(series['title']))}» ✅{hidden_note}\n"
            f"تنحذف تلقائيًا بعد {ttl} أيام.",
            link_preview_options=NO_PREVIEW,
        )
        if series["is_active"] and not existed_before:
            state.track_task(notify_subscribers(state, series, episode))

    @router.message(HasSeriesTag())
    async def tag_upload_command(message: Message) -> None:
        if message.from_user is None:
            return
        text = message.text or ""
        series_id, episode_number = parse_series_marker(text)
        if series_id is None or episode_number is None:
            return
        series = await state.db.get_series(series_id)
        if series is None:
            series_list = await state.db.list_series(active_only=False)
            await message.answer(
                f"وصل وسم <code>#s{series_id}e{episode_number}</code> لكن ما في مسلسل رقم "
                f"<b>{series_id}</b>.\nالمسلسلات الموجودة حاليًا:\n{_series_lines(series_list)}\n"
                "أرسل الوسم بالرقم الصحيح.",
                link_preview_options=NO_PREVIEW,
            )
            return
        quality = parse_quality(text)
        state.pending_add[message.from_user.id] = {
            "series_id": series_id,
            "episode_number": episode_number,
            "quality": quality,
            "title": "",
        }
        await message.answer(
            f"تمام — أرسل الآن فيديو (أو ملف) الحلقة {episode_number} بجودة {quality}p من "
            f"«{html.escape(str(series['title']))}» في هذي المحادثة (ولو مُعاد توجيهه).",
            link_preview_options=NO_PREVIEW,
        )

    @router.message(AdminMediaFilter(state))
    async def tag_media_upload(message: Message) -> None:
        if message.from_user is None:
            return
        media = extract_media(message)
        if media is None:
            return
        media_type, file_id = media
        caption = message.caption or ""
        pending = state.pending_add.pop(message.from_user.id, None)

        if pending is not None:
            series = await state.db.get_series(int(pending["series_id"]))
            if series is None:
                await message.answer(
                    "المسلسل المطلوب ما عاد موجود (انحذف). أعد إرسال رسالة الوسم مع رقم مسلسل موجود.",
                    link_preview_options=NO_PREVIEW,
                )
                return
            quality = str(pending.get("quality") or DEFAULT_QUALITY)
            title = str(pending.get("title") or clean_caption(caption))
            await register_episode(
                message,
                series,
                int(pending["episode_number"]),
                quality,
                title,
                file_id,
                media_type,
            )
            return

        series, episode_number, quality, missing_series_id = await _resolve_target(
            state, caption
        )
        if series is None:
            series_list = await state.db.list_series(active_only=False)
            if missing_series_id is not None:
                marker = f"#s{missing_series_id}e{episode_number or '...'}"
                await message.answer(
                    f"وصل فيديو بوسم <code>{marker}</code> لكن ما في مسلسل رقم "
                    f"<b>{missing_series_id}</b>.\nالمسلسلات الموجودة حاليًا:\n"
                    f"{_series_lines(series_list)}\n"
                    "أعد إرسال الفيديو بالرقم الصحيح أو أضفه بـ /addseries.",
                    link_preview_options=NO_PREVIEW,
                )
            else:
                await message.answer(
                    "ما عرفت المسلسل من كابشن الفيديو.\n"
                    f"المسلسلات الموجودة حاليًا:\n{_series_lines(series_list)}\n"
                    "لو الفيديو من «شاهد وياي» فالبوت يقرأ المسلسل والحلقة والجودة من كابشنه "
                    "تلقائيًا — أضف المسلسل بـ /addseries ثم أعد توجيه الفيديو.\n"
                    "أو أرسل وسمًا مثل <code>#s2e59 720</code> في رسالة قبل الفيديو.",
                    link_preview_options=NO_PREVIEW,
                )
            return

        if episode_number is None:
            episode_number = await state.db.next_episode_number(int(series["id"]))
        await register_episode(
            message,
            series,
            episode_number,
            quality,
            clean_caption(caption),
            file_id,
            media_type,
        )

    return router
