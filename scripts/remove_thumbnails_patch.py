#!/usr/bin/env python3
import sys
from pathlib import Path


def replace(path, old, new, count=1):
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    found = text.count(old)
    if found != count:
        print(f"MISMATCH {path}: expected {count}, found {found} for {old[:80]!r}")
        sys.exit(1)
    p.write_text(text.replace(old, new), encoding="utf-8")
    print("patched", path)


# ---- app/delivery.py -------------------------------------------------------
replace(
    "app/delivery.py",
    r'''    """Send one episode to a user. The only path that sends video to users.

    Custom cover photos are applied by the background thumbnail worker (GitHub Actions):
    it re-uploads the video to the channel together with the 320x180 JPEG (Telegram only
    honours sendVideo's thumbnail with an actual upload, not with a file_id) and points the
    episode row at the new channel message. Delivery therefore always copies the source post.
    """''',
    r'''    """Send one episode to a user. The only path that sends video to users.

    Always copies the stored channel post (copy_message) with the episode caption, so the
    user gets the original video and its original preview.
    """''',
)

# ---- app/state.py ----------------------------------------------------------
replace(
    "app/state.py",
    r'''    pending_thumb: dict[int, dict[str, Any]] = field(default_factory=dict)
''',
    "",
)

# ---- app/db.py -------------------------------------------------------------
replace(
    "app/db.py",
    r'''    source_message_id INTEGER NOT NULL,
    file_id TEXT,
    thumbnail TEXT,
    media_type TEXT NOT NULL DEFAULT 'video',
    added_at TEXT NOT NULL,
''',
    r'''    source_message_id INTEGER NOT NULL,
    file_id TEXT,
    media_type TEXT NOT NULL DEFAULT 'video',
    added_at TEXT NOT NULL,
''',
)
replace(
    "app/db.py",
    r'''    "ALTER TABLE episodes ADD COLUMN IF NOT EXISTS thumbnail TEXT",
''',
    r'''    "ALTER TABLE episodes DROP COLUMN IF EXISTS thumbnail",
''',
)
replace(
    "app/db.py",
    r'''        if "thumbnail" not in columns:
            await self._conn.execute("ALTER TABLE episodes ADD COLUMN thumbnail TEXT")
            await self._conn.commit()
        if "quality" in columns:
''',
    r'''        if "quality" in columns:
''',
)
replace(
    "app/db.py",
    r'''        finally:
            await self._conn.execute("PRAGMA foreign_keys=ON")
        cur = await self._conn.execute("PRAGMA table_info(episodes)")
        cols = {row["name"] for row in await cur.fetchall()}
        await cur.close()
        if "thumbnail" not in cols:
            await self._conn.execute("ALTER TABLE episodes ADD COLUMN thumbnail TEXT")
            await self._conn.commit()
''',
    r'''        finally:
            await self._conn.execute("PRAGMA foreign_keys=ON")
''',
)
replace(
    "app/db.py",
    r'''        ttl_days: int,
        quality: str = DEFAULT_QUALITY,
        thumbnail: str | None = None,
    ) -> dict:
''',
    r'''        ttl_days: int,
        quality: str = DEFAULT_QUALITY,
    ) -> dict:
''',
)
replace(
    "app/db.py",
    r'''                "INSERT INTO episodes (series_id, episode_number, quality, title, source_chat_id, "
                "source_message_id, file_id, thumbnail, media_type, added_at, expires_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(series_id, episode_number, quality) DO UPDATE SET "
                "title = excluded.title, source_chat_id = excluded.source_chat_id, "
                "source_message_id = excluded.source_message_id, file_id = excluded.file_id, "
                "thumbnail = COALESCE(excluded.thumbnail, episodes.thumbnail), "
                "media_type = excluded.media_type, added_at = excluded.added_at, "
                "expires_at = excluded.expires_at, deleted_at = NULL, deleted_from_channel = 0",
                (
                    series_id,
                    episode_number,
                    quality,
                    title.strip(),
                    source_chat_id,
                    source_message_id,
                    file_id,
                    thumbnail,
                    media_type,
                    to_iso(now),
                    to_iso(expires),
                ),
''',
    r'''                "INSERT INTO episodes (series_id, episode_number, quality, title, source_chat_id, "
                "source_message_id, file_id, media_type, added_at, expires_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(series_id, episode_number, quality) DO UPDATE SET "
                "title = excluded.title, source_chat_id = excluded.source_chat_id, "
                "source_message_id = excluded.source_message_id, file_id = excluded.file_id, "
                "media_type = excluded.media_type, added_at = excluded.added_at, "
                "expires_at = excluded.expires_at, deleted_at = NULL, deleted_from_channel = 0",
                (
                    series_id,
                    episode_number,
                    quality,
                    title.strip(),
                    source_chat_id,
                    source_message_id,
                    file_id,
                    media_type,
                    to_iso(now),
                    to_iso(expires),
                ),
''',
)
replace(
    "app/db.py",
    r'''    async def set_episode_thumbnail(self, episode_id: int, thumbnail: str) -> bool:
        """Set or replace the custom cover photo (file_id) of one episode."""
        async with self._write_lock:
            changed = await self._run(
                "UPDATE episodes SET thumbnail = ? WHERE id = ?",
                (thumbnail, episode_id),
            )
        return changed > 0

''',
    "",
)

# ---- app/handlers/admin.py -------------------------------------------------
replace(
    "app/handlers/admin.py",
    "from ..utils import DEFAULT_QUALITY, clean_caption, extract_media, normalize_quality\n",
    "from ..utils import DEFAULT_QUALITY, clean_caption, normalize_quality\n",
)
replace(
    "app/handlers/admin.py",
    r'''        "بعد الفيديو أرسل صورة مصغّرة للحلقة (أو /skip) — تُحفظ الصورة وتظهر مع الحلقة للمستخدم.\n"
''',
    r'''        "أو أعد توجيه الفيديو للبوت مباشرة — يُحفظ فورًا؛ لو الكابشن فيه وسم #s2e59 (أو #s2e59 720) يُستخدم، وإلا يُقرأ المسلسل ورقم الحلقة من كابشن الفيديو الأصلي، والجودة الافتراضية 720.\n"
''',
)
replace(
    "app/handlers/admin.py",
    r'''        pending = state.pending_add.get(user_id)
        if pending is not None:
            state.pending_add.pop(user_id, None)
            media = extract_media(message)
            if media is None:
                await message.answer(
                    "الرسالة ما فيها فيديو أو ملف. أعد الأمر /addep ثم أرسل الفيديو.",
                    link_preview_options=NO_PREVIEW,
                )
                return
            media_type, file_id = media
            series = await state.db.get_series(int(pending["series_id"]))
            if series is None:
                await message.answer(
                    "المسلسل المطلوب ما عاد موجود (انحذف). أعد /addep مع رقم مسلسل موجود.",
                    link_preview_options=NO_PREVIEW,
                )
                return
            series_title = series["title"]
            quality = str(pending.get("quality") or DEFAULT_QUALITY)
            ttl = state.settings.episode_ttl_days
            episode = await state.db.add_episode(
                series_id=int(pending["series_id"]),
                episode_number=int(pending["episode_number"]),
                quality=quality,
                title=str(pending.get("title") or clean_caption(message.caption)),
                source_chat_id=message.chat.id,
                source_message_id=message.message_id,
                file_id=file_id,
                thumbnail=str(pending.get("thumbnail") or "") or None,
                media_type=media_type,
                ttl_days=ttl,
            )
            await message.answer(
                f"تمت إضافة الحلقة {episode['episode_number']} بجودة {quality}p من "
                f"«{html.escape(series_title)}» ✅\nتنحذف تلقائيًا بعد {ttl} أيام.",
                link_preview_options=NO_PREVIEW,
            )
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
            return

''',
    "",
)

# ---- app/handlers/admin_tags.py -------------------------------------------
NEW_ADMIN_TAGS = r'''from __future__ import annotations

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
_ALEF = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا"})
_INVISIBLE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
_EPISODE_PATTERNS = (
    re.compile(r"(?:الحلقة|حلقه|حلقة|حلق|حـ|ح)\s*[:\-]?\s*(\d{1,4})"),
    re.compile(r"\b(?:episode|ep|e)\s*[:\-]?\s*(\d{1,4})\b", re.IGNORECASE),
)
_QUALITY_TOKENS = {"1080", "720", "480"}


def _normalize(value: str | None) -> str:
    text = _INVISIBLE_RE.sub("", value or "").translate(_ARABIC_DIGITS).translate(_ALEF).lower()
    return " ".join(text.split())


def _episode_from_caption(normalized: str) -> int | None:
    for pattern in _EPISODE_PATTERNS:
        match = pattern.search(normalized)
        if match:
            return int(match.group(1))
    for token in re.findall(r"\d{1,4}", normalized):
        value = int(token)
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
                    "أضف في وصف الفيديو وسمًا مثل <code>#s2e59</code> (أو <code>#s2e59 720</code>) "
                    "ثم أعد توجيهه، أو أرسل الوسم في رسالة أول قبل الفيديو.",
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
'''
Path("app/handlers/admin_tags.py").write_text(NEW_ADMIN_TAGS, encoding="utf-8")
print("rewrote app/handlers/admin_tags.py")

# ---- tests/test_tag_upload.py ---------------------------------------------
NEW_TEST = r'''import asyncio
import unittest
from types import SimpleNamespace

from app.db import Database
from app.handlers.admin import admin_help_text
from app.handlers.admin_tags import (
    AdminMediaFilter,
    HasSeriesTag,
    build_admin_tag_router,
)
from app.state import AppState


class FakeMedia:
    def __init__(self, file_id: str) -> None:
        self.file_id = file_id


class FakeMessage:
    def __init__(
        self,
        *,
        user_id: int = 99,
        chat_id: int = 99,
        message_id: int = 1,
        text: str | None = None,
        caption: str | None = None,
        video: FakeMedia | None = None,
        document: FakeMedia | None = None,
    ) -> None:
        self.from_user = SimpleNamespace(id=user_id)
        self.chat = SimpleNamespace(id=chat_id)
        self.message_id = message_id
        self.text = text
        self.caption = caption
        self.video = video
        self.document = document
        self.animation = None
        self.answers: list[str] = []

    async def answer(self, text: str, **kwargs):
        self.answers.append(text)
        return None


class FakeBot:
    def __init__(self) -> None:
        self.next_id = 1000
        self.sent: list[dict] = []

    async def send_message(self, chat_id: int, text: str, **kwargs):
        self.next_id += 1
        self.sent.append({"chat_id": chat_id, "text": text, "kwargs": kwargs})
        return SimpleNamespace(message_id=self.next_id)

    async def delete_message(self, chat_id: int, message_id: int) -> None:
        return None


class TagUploadTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.bot = FakeBot()
        settings = SimpleNamespace(
            admin_ids=(99,), episode_ttl_days=7, default_channel_id=None
        )
        self.state = AppState(settings=settings, db=Database(":memory:"), bot=self.bot)
        await self.state.db.connect()
        self.series_id = await self.state.db.create_series("حب اسود")
        await self.state.db.create_series("سكرة الحب")
        router = build_admin_tag_router(self.state)
        self.handlers = {
            handler.callback.__name__: handler.callback
            for handler in router.message.handlers
        }
        self.handler_names = {
            handler.callback.__name__ for handler in router.message.handlers
        }

    async def asyncTearDown(self) -> None:
        await self.state.shutdown_tasks()
        await self.state.db.close()

    async def _send_text(self, text: str) -> FakeMessage:
        message = FakeMessage(text=text, message_id=1)
        await self.handlers["tag_upload_command"](message)
        return message

    async def _send_media(
        self,
        *,
        message_id: int,
        caption: str | None = None,
        file_id: str = "v1",
        doc: bool = False,
    ) -> FakeMessage:
        message = FakeMessage(
            message_id=message_id,
            caption=caption,
            video=None if doc else FakeMedia(file_id),
            document=FakeMedia(file_id) if doc else None,
        )
        await self.handlers["tag_media_upload"](message)
        if self.state._tasks:
            await asyncio.gather(*list(self.state._tasks))
        return message

    async def test_tag_text_then_forwarded_video_registers_1080(self) -> None:
        tag = await self._send_text(f"#s{self.series_id}e59 1080")
        pending = self.state.pending_add[99]
        self.assertEqual(pending["series_id"], self.series_id)
        self.assertEqual(pending["episode_number"], 59)
        self.assertEqual(pending["quality"], "1080")
        self.assertIn("1080", tag.answers[-1])

        media = await self._send_media(
            message_id=700,
            caption="حب اسود | حـ 59 | 1080p FHD",
            file_id="vid1080",
        )
        self.assertTrue(any("الحلقة 59 بجودة 1080p" in a for a in media.answers))
        self.assertFalse(any("مصغّرة" in a or "/skip" in a for a in media.answers))
        self.assertNotIn(99, self.state.pending_add)

        episode = await self.state.db.get_episode_by_number(self.series_id, 59)
        assert episode is not None
        self.assertEqual(episode["quality"], "1080")
        self.assertEqual(episode["source_message_id"], 700)
        self.assertEqual(episode["source_chat_id"], 99)
        self.assertEqual(episode["file_id"], "vid1080")
        self.assertEqual(await self.state.db.next_episode_number(self.series_id), 60)

    async def test_caption_tag_without_text_registers_1080(self) -> None:
        media = await self._send_media(
            message_id=701,
            caption=f"#s{self.series_id}e5 1080p",
            file_id="vid",
        )
        self.assertTrue(any("الحلقة 5 بجودة 1080p" in a for a in media.answers))
        episode = await self.state.db.get_episode_by_number(self.series_id, 5)
        assert episode is not None
        self.assertEqual(episode["quality"], "1080")

    async def test_forwarded_video_with_original_caption_saved_immediately(self) -> None:
        media = await self._send_media(
            message_id=720,
            caption="حب اسود | حـ 59 | 1080p FHD",
            file_id="vid_orig",
        )
        self.assertTrue(any("الحلقة 59 بجودة 1080p" in a for a in media.answers))
        self.assertFalse(any("مصغّرة" in a or "/skip" in a for a in media.answers))
        episode = await self.state.db.get_episode_by_number(self.series_id, 59)
        assert episode is not None
        self.assertEqual(episode["quality"], "1080")
        self.assertEqual(episode["source_message_id"], 720)
        self.assertEqual(episode["file_id"], "vid_orig")

    async def test_forwarded_video_with_tag_caption_defaults_to_720(self) -> None:
        media = await self._send_media(
            message_id=721, caption=f"#s{self.series_id}e7", file_id="vid720"
        )
        self.assertTrue(any("الحلقة 7 بجودة 720p" in a for a in media.answers))
        episode = await self.state.db.get_episode_by_number(self.series_id, 7)
        assert episode is not None
        self.assertEqual(episode["quality"], "720")

    async def test_document_upload_uses_default_quality(self) -> None:
        await self._send_text(f"#s{self.series_id}e6")
        media = await self._send_media(message_id=702, doc=True, file_id="doc6")
        self.assertTrue(any("بجودة 720p" in a for a in media.answers))
        episode = await self.state.db.get_episode_by_number(self.series_id, 6)
        assert episode is not None
        self.assertEqual(episode["quality"], "720")
        self.assertEqual(episode["media_type"], "document")

    async def test_replaces_same_quality_row(self) -> None:
        await self._send_text(f"#s{self.series_id}e59 1080")
        await self._send_media(message_id=703, file_id="first")
        first = await self.state.db.get_episode_by_number(self.series_id, 59)
        assert first is not None
        await self._send_text(f"#s{self.series_id}e59 1080")
        await self._send_media(message_id=704, file_id="second")
        second = await self.state.db.get_episode_by_number(self.series_id, 59)
        assert second is not None
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(second["source_message_id"], 704)
        self.assertEqual(second["file_id"], "second")
        active = await self.state.db.list_active_qualities(self.series_id, 59)
        self.assertEqual([r["quality"] for r in active], ["1080"])

    async def test_unknown_series_tag_replies(self) -> None:
        message = await self._send_text("#s99e59 1080")
        self.assertNotIn(99, self.state.pending_add)
        self.assertIn("ما في مسلسل", message.answers[-1])

    async def test_unknown_series_caption_video_replies(self) -> None:
        media = await self._send_media(message_id=722, caption="#s99e59 720", file_id="v")
        self.assertIn("ما في مسلسل", media.answers[-1])

    async def test_three_then_two_quality_screen_and_notifications(self) -> None:
        subscriber = 555
        await self.state.db.toggle_subscription(subscriber, self.series_id)
        for q, mid in (("1080", 710), ("720", 711)):
            await self._send_text(f"#s{self.series_id}e9 {q}")
            await self._send_media(message_id=mid, file_id=f"v{q}")
        notified = [m for m in self.bot.sent if m["chat_id"] == subscriber]
        self.assertEqual(len(notified), 1)
        self.assertIn("حلقة جديدة", notified[0]["text"])

        self.bot.sent.clear()
        await self._send_text(f"#s{self.series_id}e9 480")
        await self._send_media(message_id=712, file_id="v480")
        self.assertEqual([m for m in self.bot.sent if m["chat_id"] == subscriber], [])
        active = await self.state.db.list_active_qualities(self.series_id, 9)
        self.assertEqual([r["quality"] for r in active], ["1080", "720", "480"])

    async def test_filters(self) -> None:
        tag_filter = HasSeriesTag()
        self.assertTrue(await tag_filter(FakeMessage(text="#s2e59 1080")))
        self.assertFalse(await tag_filter(FakeMessage(text="مرحبا")))
        self.assertFalse(await tag_filter(FakeMessage(text="/start")))

        media_filter = AdminMediaFilter(self.state)
        self.assertTrue(await media_filter(FakeMessage(video=FakeMedia("v"))))
        self.state.pending_channel[99] = 1.0
        self.assertFalse(await media_filter(FakeMessage(video=FakeMedia("v"))))

    async def test_no_thumbnail_flow_left(self) -> None:
        self.assertNotIn("admin_photo", self.handler_names)
        self.assertNotIn("skip_thumbnail", self.handler_names)
        help_text = admin_help_text()
        self.assertNotIn("مصغّرة", help_text)
        self.assertNotIn("/skip", help_text)


if __name__ == "__main__":
    unittest.main()
'''
Path("tests/test_tag_upload.py").write_text(NEW_TEST, encoding="utf-8")
print("rewrote tests/test_tag_upload.py")

# ---- tests/test_admin_help.py ---------------------------------------------
replace(
    "tests/test_admin_help.py",
    r'''        self.assertIn("رقم_المسلسل رقم_الحلقة", text)
''',
    r'''        self.assertIn("رقم_المسلسل رقم_الحلقة", text)
        self.assertNotIn("مصغّرة", text)
        self.assertNotIn("/skip", text)
''',
)

# ---- README.md -------------------------------------------------------------
replace(
    "README.md",
    "   - يدويًا من خاص البوت: `/addep 2 59 480 عنوان اختياري` ثم أرسل الفيديو.\n",
    "   - يدويًا من خاص البوت: `/addep 2 59 480 عنوان اختياري` ثم أرسل الفيديو.\n"
    "   - أو أعد توجيه الفيديو إلى خاص البوت مباشرة: يُحفظ فورًا بدون أي خطوة إضافية. لو الكابشن فيه وسم `#s2e59 720` أو `#s2e59` يُستخدم؛ وإلا يُقرأ اسم المسلسل ورقم الحلقة والجودة من كابشن الفيديو الأصلي (مثل «حب اسود | حـ 59 | 1080p FHD»)، والجودة الافتراضية 720.\n",
)
replace(
    "README.md",
    "- `app/handlers/admin.py` — أوامر الإدارة (منها `/delepe` بجودة اختيارية و`/addep` بجودة اختيارية)\n",
    "- `app/handlers/admin.py` و`app/handlers/admin_tags.py` — أوامر الإدارة (منها `/delepe` بجودة اختيارية و`/addep` بجودة اختيارية) واستقبال الفيديو المُعاد توجيهه للبوت وحفظه فورًا\n",
)

# ---- scripts/upload_episode.py --------------------------------------------
replace(
    "scripts/upload_episode.py",
    r'''Uses a local Bot API server on 127.0.0.1:8081 (--local) so videos over 50 MB can be sent.
Extracts a clear frame (about 10% into the video) as a 320x180 JPEG thumbnail (<200 KB) and
sends it with the video so forwarded posts show a good preview instead of a blurry first frame.
Because Telegram does not deliver channel_post updates for a bot's own channel posts, the
''',
    r'''Uses a local Bot API server on 127.0.0.1:8081 (--local) so videos over 50 MB can be sent.
Because Telegram does not deliver channel_post updates for a bot's own channel posts, the
''',
)
replace(
    "scripts/upload_episode.py",
    r'''def make_thumb(path: Path, dur: int) -> Path | None:
    """Extract a clear frame ~10% into the video as a 320x180 JPEG under 200 KB."""
    thumb = path.with_suffix(".thumb.jpg")
    ss = max(1, min(int((dur or 60) * 0.1), 300))
    for w, h, q in ((320, 180, "4"), (320, 180, "8"), (160, 90, "8")):
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-ss", str(ss), "-i", str(path), "-frames:v", "1",
            "-vf", f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black",
            "-q:v", q, str(thumb),
        ]
        subprocess.run(cmd)
        if thumb.exists() and 0 < thumb.stat().st_size <= 200_000:
            log(f"thumbnail {thumb.name} {w}x{h} {thumb.stat().st_size} bytes at {ss}s")
            return thumb
    if thumb.exists():
        log(f"thumbnail too large ({thumb.stat().st_size} bytes); sending without")
    else:
        log("thumbnail generation failed; sending without")
    return None


''',
    "",
)
replace(
    "scripts/upload_episode.py",
    r'''    log(f"uploading {path.name} {w}x{h} {dur}s caption={caption!r}")
    thumb = make_thumb(path, dur)
    url = f"{LOCAL_API}/bot{TOKEN}/sendVideo"
''',
    r'''    log(f"uploading {path.name} {w}x{h} {dur}s caption={caption!r}")
    url = f"{LOCAL_API}/bot{TOKEN}/sendVideo"
''',
)
replace(
    "scripts/upload_episode.py",
    r'''    if thumb:
        data["thumbnail"] = f"file://{thumb}"
    r = requests.post(url, data=data, timeout=3600)
''',
    r'''    r = requests.post(url, data=data, timeout=3600)
''',
)
replace(
    "scripts/upload_episode.py",
    r'''        data2 = {k: v for k, v in data.items() if k in keep}
        if thumb:
            files["thumbnail"] = (thumb.name, open(thumb, "rb"), "image/jpeg")
        r2 = requests.post(url, data=data2, files=files, timeout=3600)
''',
    r'''        data2 = {k: v for k, v in data.items() if k in keep}
        r2 = requests.post(url, data=data2, files=files, timeout=3600)
''',
)

# ---- .github/workflows/db-check.yml ---------------------------------------
replace(
    ".github/workflows/db-check.yml",
    "SELECT id, series_id, episode_number, quality, source_chat_id, source_message_id, title, added_at, expires_at, deleted_at, thumbnail IS NOT NULL AS has_thumb FROM episodes WHERE series_id=$1 AND episode_number=$2 ORDER BY quality",
    "SELECT id, series_id, episode_number, quality, source_chat_id, source_message_id, title, added_at, expires_at, deleted_at FROM episodes WHERE series_id=$1 AND episode_number=$2 ORDER BY quality",
)
replace(
    ".github/workflows/db-check.yml",
    "SELECT episode_number, quality, source_chat_id, source_message_id, expires_at, thumbnail IS NOT NULL AS has_thumb FROM episodes WHERE series_id=$1 AND deleted_at IS NULL AND expires_at > $2 ORDER BY episode_number DESC, quality",
    "SELECT episode_number, quality, source_chat_id, source_message_id, expires_at FROM episodes WHERE series_id=$1 AND deleted_at IS NULL AND expires_at > $2 ORDER BY episode_number DESC, quality",
)
replace(
    ".github/workflows/db-check.yml",
    "SELECT id, episode_number, quality, source_chat_id, source_message_id, added_at, expires_at, deleted_at, thumbnail IS NOT NULL AS has_thumb FROM episodes WHERE series_id=$1 ORDER BY id DESC LIMIT 20",
    "SELECT id, episode_number, quality, source_chat_id, source_message_id, added_at, expires_at, deleted_at FROM episodes WHERE series_id=$1 ORDER BY id DESC LIMIT 20",
)

# ---- delete thumbnail-only files (and this temp patch itself) -------------
for rel in (
    "tests/test_thumbnail.py",
    "scripts/apply_thumbnails.py",
    ".github/workflows/apply-thumbnails.yml",
    ".github/workflows/patch-thumbnails.yml",
    ".github/workflows/fix-patch-file.yml",
    ".github/workflows/remove-thumbnails.yml",
    "scripts/remove_thumbnails_patch.py",
):
    p = Path(rel)
    if p.exists():
        p.unlink()
        print("deleted", rel)

print("PATCH DONE")
