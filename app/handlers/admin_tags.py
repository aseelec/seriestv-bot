from __future__ import annotations

import html
import logging

from aiogram import F, Router
from aiogram.filters import BaseFilter, Command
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


class HasSeriesTag(BaseFilter):
    """Matches admin text messages carrying a full #s<series>e<episode> tag."""

    async def __call__(self, message: Message) -> bool:
        text = message.text or ""
        if not text or text.startswith("/"):
            return False
        series_id, episode_number = parse_series_marker(text)
        return series_id is not None and episode_number is not None


class AdminMediaTagFilter(BaseFilter):
    """Matches admin media messages that belong to the tag-then-video upload flow."""

    def __init__(self, state: AppState) -> None:
        self.state = state

    async def __call__(self, message: Message) -> bool:
        user = message.from_user
        if user is None:
            return False
        if user.id in self.state.pending_channel:
            # /setchannel waits for a forwarded post; keep that flow untouched.
            return False
        if user.id in self.state.pending_add:
            return extract_media(message) is not None
        caption = message.caption or ""
        series_id, episode_number = parse_series_marker(caption)
        return (
            series_id is not None
            and episode_number is not None
            and extract_media(message) is not None
        )


def _series_lines(series_list: list[dict]) -> str:
    if not series_list:
        return "ما في مسلسلات بعد — أضف واحدًا بـ /addseries"
    return "\n".join(
        f"<code>{item['id']}</code>. {html.escape(str(item['title']))}"
        for item in series_list
    )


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
        thumbnail: str | None = None,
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
            thumbnail=thumbnail,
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
        if message.from_user is not None:
            state.pending_thumb[message.from_user.id] = {
                "episode_id": int(episode["id"]),
                "series_id": int(episode["series_id"]),
                "episode_number": int(episode["episode_number"]),
                "quality": quality,
            }
            await message.answer(
                f"🖼️ أرسل صورة مصغّرة للحلقة {episode['episode_number']} بجودة {quality}p الآن (أو /skip لتجاهلها).",
                link_preview_options=NO_PREVIEW,
            )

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

    @router.message(AdminMediaTagFilter(state))
    async def tag_media_upload(message: Message) -> None:
        if message.from_user is None:
            return
        media = extract_media(message)
        if media is None:
            return
        media_type, file_id = media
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
            title = str(pending.get("title") or clean_caption(message.caption))
            await register_episode(
                message,
                series,
                int(pending["episode_number"]),
                quality,
                title,
                file_id,
                media_type,
                thumbnail=str(pending.get("thumbnail") or "") or None,
            )
            return

        caption = message.caption or ""
        series_id, episode_number = parse_series_marker(caption)
        if series_id is None or episode_number is None:
            return
        series = await state.db.get_series(series_id)
        if series is None:
            series_list = await state.db.list_series(active_only=False)
            await message.answer(
                f"وصل فيديو بوسم <code>#s{series_id}e{episode_number}</code> لكن ما في مسلسل رقم "
                f"<b>{series_id}</b>.\nالمسلسلات الموجودة حاليًا:\n{_series_lines(series_list)}",
                link_preview_options=NO_PREVIEW,
            )
            return
        await register_episode(
            message,
            series,
            episode_number,
            parse_quality(caption),
            clean_caption(caption),
            file_id,
            media_type,
        )

    @router.message(F.photo)
    async def admin_photo(message: Message) -> None:
        if message.from_user is None or not message.photo:
            return
        file_id = message.photo[-1].file_id
        caption = message.caption or ""
        series_id, episode_number = parse_series_marker(caption)
        if series_id is not None and episode_number is not None:
            state.pending_thumb.pop(message.from_user.id, None)
            series = await state.db.get_series(series_id)
            if series is None:
                series_list = await state.db.list_series(active_only=False)
                await message.answer(
                    f"صورة بوسم <code>#s{series_id}e{episode_number}</code> لكن ما في مسلسل رقم "
                    f"<b>{series_id}</b>.\nالمسلسلات الموجودة حاليًا:\n{_series_lines(series_list)}",
                    link_preview_options=NO_PREVIEW,
                )
                return
            quality = parse_quality(caption)
            rows = await state.db.episodes_by_number(series_id, episode_number, quality)
            live = [r for r in rows if r.get("deleted_at") is None]
            if live:
                for row in live:
                    await state.db.set_episode_thumbnail(int(row["id"]), file_id)
                await message.answer(
                    f"✅ تم حفظ الصورة المصغّرة للحلقة {episode_number} بجودة {quality}p من "
                    f"«{html.escape(str(series['title']))}».\n"
                    "تظهر المعاينة الجديدة للمستخدمين تلقائيًا خلال دقايق.",
                    link_preview_options=NO_PREVIEW,
                )
            else:
                state.pending_add[message.from_user.id] = {
                    "series_id": series_id,
                    "episode_number": episode_number,
                    "quality": quality,
                    "title": "",
                    "thumbnail": file_id,
                }
                await message.answer(
                    f"📷 حفظت الصورة المصغّرة — أرسل الآن فيديو الحلقة {episode_number} بجودة "
                    f"{quality}p من «{html.escape(str(series['title']))}».\n",
                    link_preview_options=NO_PREVIEW,
                )
            return

        pending_add = state.pending_add.get(message.from_user.id)
        if pending_add is not None:
            pending_add["thumbnail"] = file_id
            await message.answer(
                f"📷 حفظت الصورة المصغّرة — أرسل الآن فيديو الحلقة {pending_add['episode_number']} بجودة "
                f"{pending_add.get('quality')}p.",
                link_preview_options=NO_PREVIEW,
            )
            return

        pending = state.pending_thumb.pop(message.from_user.id, None)
        if pending is None:
            await message.answer(
                "أرسل الصورة مع وسم الحلقة في الكابشن (مثل <code>#s3e12 720</code>) لتُحفظ كصورة مصغّرة، "
                "أو أرسلها بعد رفع الفيديو أول ما أطلبها.",
                link_preview_options=NO_PREVIEW,
            )
            return
        saved = await state.db.set_episode_thumbnail(int(pending["episode_id"]), file_id)
        if saved:
            await message.answer(
                f"✅ تم حفظ الصورة المصغّرة للحلقة {pending['episode_number']} بجودة {pending['quality']}p.\n"
                "تظهر المعاينة الجديدة للمستخدمين تلقائيًا خلال دقايق.",
                link_preview_options=NO_PREVIEW,
            )
        else:
            await message.answer(
                "ما لقيت الحلقة في القاعدة. أرسل الصورة مع الوسم في الكابشن.",
                link_preview_options=NO_PREVIEW,
            )

    @router.message(Command("skip"))
    async def skip_thumbnail(message: Message) -> None:
        if message.from_user is None:
            return
        pending = state.pending_thumb.pop(message.from_user.id, None)
        if pending is None:
            await message.answer(
                "ما في صورة مصغّرة مطلوبة الحين.", link_preview_options=NO_PREVIEW
            )
            return
        await message.answer(
            f"تمام — الحلقة {pending['episode_number']} بجودة {pending['quality']}p بدون صورة مصغّرة مخصصة.",
            link_preview_options=NO_PREVIEW,
        )

    return router
