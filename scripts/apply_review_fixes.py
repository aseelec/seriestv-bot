from pathlib import Path


def patch(path: str, pairs: list[tuple[str, str]]) -> None:
    p = Path(path)
    s = p.read_text(encoding="utf-8")
    for old, new in pairs:
        count = s.count(old)
        if count != 1:
            raise SystemExit(f"pattern count={count} in {path}: {old[:120]!r}")
        s = s.replace(old, new, 1)
    p.write_text(s, encoding="utf-8")
    print("patched", path)


patch("app/db.py", [
    (
        r"""        self._conn: aiosqlite.Connection | None = None
        self._pool: Any = None
        self._write_lock = asyncio.Lock()
""",
        r"""        self._conn: aiosqlite.Connection | None = None
        self._pool: Any = None
        self._write_lock = asyncio.Lock()
        self._connect_lock = asyncio.Lock()
""",
    ),
    (
        r"""        dsn, sslmode = _pg_dsn(self.url)
        self._pool = await asyncpg.create_pool(
            dsn=dsn,
            ssl=sslmode,
            min_size=0,
            max_size=4,
            max_inactive_connection_lifetime=30,
            command_timeout=30,
            statement_cache_size=0,
            timeout=30,
        )
        async with self._pool.acquire() as conn:
            for statement in SCHEMA_PG.split(";"):
                stmt = statement.strip()
                if stmt:
                    await conn.execute(stmt)
""",
        r"""        async with self._connect_lock:
            if self._pool is not None:
                return
            dsn, sslmode = _pg_dsn(self.url)
            pool = await asyncpg.create_pool(
                dsn=dsn,
                ssl=sslmode,
                min_size=0,
                max_size=4,
                max_inactive_connection_lifetime=30,
                command_timeout=30,
                statement_cache_size=0,
                timeout=30,
            )
            try:
                async with pool.acquire() as conn:
                    for statement in SCHEMA_PG.split(";"):
                        stmt = statement.strip()
                        if stmt:
                            await conn.execute(stmt)
            except Exception:
                await pool.close()
                raise
            self._pool = pool
""",
    ),
])

patch("app/state.py", [
    (
        r"""from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardMarkup, LinkPreviewOptions, Message
""",
        r"""from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from aiogram.types import InlineKeyboardMarkup, LinkPreviewOptions, Message
""",
    ),
    (
        r"""    # Simple double-click guard: (user_id, episode_id) -> monotonic time.
    recent_deliveries: dict[tuple[int, int], float] = field(default_factory=dict)

    _tasks: list[asyncio.Task] = field(default_factory=list)
""",
        r"""    # Simple double-click guard: (user_id, episode_id) -> monotonic time.
    recent_deliveries: dict[tuple[int, int], float] = field(default_factory=dict)

    # Serializes subscriber broadcasts (new-episode notifications).
    notify_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    _tasks: list[asyncio.Task] = field(default_factory=list)
""",
    ),
    (
        r'''        """Send a list / buttons message, replacing this chat's previous one."""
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
''',
        r'''        """Send a list / buttons message, replacing this chat's previous one."""
        sent: Message | None = None
        for attempt in range(2):
            try:
                sent = await self.bot.send_message(
                    chat_id,
                    text,
                    reply_markup=reply_markup,
                    link_preview_options=NO_PREVIEW,
                )
                break
            except TelegramRetryAfter as exc:
                if attempt == 1:
                    log.warning(
                        "rate limited sending list message to %s: %s", chat_id, exc
                    )
                    return None
                await asyncio.sleep(min(float(exc.retry_after), 30.0) + 0.5)
            except TelegramAPIError as exc:
                log.warning("failed to send list message to %s: %s", chat_id, exc)
                return None
        if sent is None:
            return None
        await self.adopt_list_message(chat_id, sent.message_id)
        return sent
''',
    ),
    (
        r"""        message_id = await self.db.get_last_list_message(chat_id)
        if message_id is None:
            message_id = fallback_message_id
        if message_id is None:
            return False
        deleted = await self.delete_list_message(chat_id, int(message_id))
        await self.db.clear_last_list_message(chat_id, int(message_id))
        return deleted
""",
        r"""        stored_id = await self.db.get_last_list_message(chat_id)
        target = stored_id if stored_id is not None else fallback_message_id
        if target is None:
            return False
        if (
            stored_id is not None
            and fallback_message_id is not None
            and int(stored_id) != int(fallback_message_id)
        ):
            # The tapped message is an older list screen; delete it and keep the
            # newer list message that replaced it.
            return await self.delete_list_message(chat_id, int(fallback_message_id))
        deleted = await self.delete_list_message(chat_id, int(target))
        await self.db.clear_last_list_message(chat_id, int(target))
        return deleted
""",
    ),
])

patch("app/handlers/channel.py", [
    (
        r"""from __future__ import annotations

import html
import logging
""",
        r"""from __future__ import annotations

import asyncio
import html
import logging
""",
    ),
    (
        r"""        for user_id in subscribers:
            sent = await state.send_list_message(user_id, text, reply_markup=keyboard)
            if sent is None:
                log.info("notify failed user=%s series=%s", user_id, series["id"])
""",
        r"""        # Pace the broadcast and serialize it so concurrent channel posts cannot
        # race on each user's list message or trip Telegram's flood limit.
        async with state.notify_lock:
            for user_id in subscribers:
                sent = await state.send_list_message(user_id, text, reply_markup=keyboard)
                if sent is None:
                    log.info("notify failed user=%s series=%s", user_id, series["id"])
                await asyncio.sleep(0.05)
""",
    ),
    (
        r"""            await state.notify_admins(
                f"تمت إضافة الحلقة {episode['episode_number']} لمسلسل "
                f"«{html.escape(series['title'])}» (ID <code>{series['id']}</code>) ✅"
            )
            await notify_subscribers(series, episode)
            return
""",
        r"""            hidden_note = (
                "" if series["is_active"] else " (المسلسل مخفي: ما انبعت إشعار للمشتركين)"
            )
            await state.notify_admins(
                f"تمت إضافة الحلقة {episode['episode_number']} لمسلسل "
                f"«{html.escape(series['title'])}» (ID <code>{series['id']}</code>) ✅{hidden_note}"
            )
            if series["is_active"]:
                state.track_task(notify_subscribers(series, episode))
            return
""",
    ),
])

patch("app/handlers/user.py", [
    (
        r"""        series = await state.db.get_series(series_id)
        if not series:
            await callback.answer("المسلسل غير متاح", show_alert=True)
            return

        subscribed = await state.db.toggle_subscription(callback.from_user.id, series_id)
""",
        r"""        series = await state.db.get_series(series_id)
        if not series or not series["is_active"]:
            await callback.answer("المسلسل غير متاح", show_alert=True)
            return

        subscribed = await state.db.toggle_subscription(callback.from_user.id, series_id)
""",
    ),
    (
        r"""        episode = await state.db.get_episode(episode_id)
        if episode is None or episode["deleted_at"] is not None:
            await callback.answer("الحلقة غير متاحة", show_alert=True)
            return
""",
        r"""        episode = await state.db.get_episode(episode_id)
        if (
            episode is None
            or episode["deleted_at"] is not None
            or not episode.get("series_active", 1)
        ):
            await callback.answer("الحلقة غير متاحة", show_alert=True)
            return
""",
    ),
])

patch("app/handlers/admin.py", [
    (
        r"""            media_type, file_id = media
            series = await state.db.get_series(int(pending["series_id"]))
            series_title = series["title"] if series else "؟"
            ttl = state.settings.episode_ttl_days
""",
        r"""            media_type, file_id = media
            series = await state.db.get_series(int(pending["series_id"]))
            if series is None:
                await message.answer(
                    "المسلسل المطلوب ما عاد موجود (انحذف). أعد /addep مع رقم مسلسل موجود.",
                    link_preview_options=NO_PREVIEW,
                )
                return
            series_title = series["title"]
            ttl = state.settings.episode_ttl_days
""",
    ),
    (
        r"""        # Link a channel from a forwarded post after /setchannel with no arguments.
        if message.forward_from_chat is not None:
            started = state.pending_channel.pop(user_id, None)
            if started is not None and time.monotonic() - started < 900:
                forward_chat = message.forward_from_chat
                if forward_chat.type == ChatType.CHANNEL:
                    await apply_channel(message, str(forward_chat.id))
                    return
""",
        r"""        # Link a channel from a forwarded post after /setchannel with no arguments.
        if message.forward_from_chat is not None:
            started = state.pending_channel.get(user_id)
            if started is None:
                return
            if time.monotonic() - started >= 900:
                state.pending_channel.pop(user_id, None)
                return
            forward_chat = message.forward_from_chat
            if forward_chat.type == ChatType.CHANNEL:
                state.pending_channel.pop(user_id, None)
                await apply_channel(message, str(forward_chat.id))
                return
""",
    ),
])

patch("tests/test_list_messages.py", [
    (
        r"""    async def test_notify_admins_keyboard_replaces_previous(self) -> None:
""",
        r"""    async def test_clear_list_message_keeps_newer_stored_list(self) -> None:
        # The user taps an older list message after a newer one replaced it.
        newer = await self.state.send_list_message(7, "قائمة جديدة")
        assert newer is not None
        self.assertTrue(await self.state.clear_list_message(7, 321))
        self.assertEqual(self.bot.deleted, [(7, 321)])
        self.assertEqual(await self.state.db.get_last_list_message(7), newer.message_id)

    async def test_notify_admins_keyboard_replaces_previous(self) -> None:
""",
    ),
])

print("ALL PATCHES APPLIED")
