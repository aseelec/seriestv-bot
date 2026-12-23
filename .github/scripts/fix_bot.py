import re
from pathlib import Path


def sub(text: str, old: str, new: str, count: int = 1) -> str:
    n = text.count(old)
    assert n == count, f"expected {count} occurrence(s), got {n}: {old[:70]!r}"
    return text.replace(old, new)


def patch_db() -> None:
    p = Path("app/db.py")
    s = p.read_text(encoding="utf-8")

    old_class = (
        'class Database:\n'
        '    """Async database layer. Uses Postgres (DATABASE_URL) when set, SQLite otherwise."""'
    )
    new_class = (
        'class _NoLock:\n'
        '    """No-op stand-in for the SQLite write lock when Postgres handles concurrency."""\n'
        '\n'
        '    async def __aenter__(self) -> "_NoLock":\n'
        '        return self\n'
        '\n'
        '    async def __aexit__(self, *exc: object) -> bool:\n'
        '        return False\n'
        '\n'
        '\n'
        'class Database:\n'
        '    """Async database layer. Uses Postgres (DATABASE_URL) when set, SQLite otherwise."""'
    )
    s = sub(s, old_class, new_class)

    old_lock = (
        '        self._write_lock = asyncio.Lock()\n'
        '        self._connect_lock = asyncio.Lock()'
    )
    new_lock = (
        '        # SQLite has one connection, so writes are serialized. Postgres has a\n'
        '        # connection pool and handles concurrent writes itself: a global write\n'
        '        # lock here queued every user behind the slowest remote query and made\n'
        '        # the bot back up for many minutes at peak load.\n'
        '        self._write_lock = _NoLock() if self.is_postgres else asyncio.Lock()\n'
        '        self._connect_lock = asyncio.Lock()'
    )
    s = sub(s, old_lock, new_lock)

    old_pool = (
        '                min_size=0,\n'
        '                max_size=4,\n'
        '                max_inactive_connection_lifetime=30,\n'
        '                command_timeout=30,'
    )
    new_pool = (
        '                min_size=0,\n'
        '                max_size=10,\n'
        '                max_inactive_connection_lifetime=60,\n'
        '                command_timeout=30,'
    )
    s = sub(s, old_pool, new_pool)
    p.write_text(s, encoding="utf-8")


def patch_user() -> None:
    p = Path("app/handlers/user.py")
    s = p.read_text(encoding="utf-8")

    s = sub(
        s,
        "from aiogram.exceptions import TelegramBadRequest",
        "from aiogram.exceptions import TelegramAPIError, TelegramBadRequest",
    )
    s = s.replace("await callback.answer()", "await _safe_answer(callback)")
    s = s.replace("await callback.answer(", "await _safe_answer(callback, ")
    s, n = re.subn(
        r'await callback\.message\.answer\(\s*\n\s*("(?:[^"\\]|\\.)*"),\s*\n\s*link_preview_options=NO_PREVIEW,\s*\n\s*\)',
        r"await _safe_reply(callback.message, \1)",
        s,
    )
    assert n == 4, f"expected 4 reply blocks, got {n}"

    old_head = (
        "log = logging.getLogger(__name__)\n"
        "NO_PREVIEW = LinkPreviewOptions(is_disabled=True)"
    )
    new_head = (
        "log = logging.getLogger(__name__)\n"
        "NO_PREVIEW = LinkPreviewOptions(is_disabled=True)\n"
        "\n"
        "\n"
        "async def _safe_answer(\n"
        "    callback: CallbackQuery, text: str | None = None, *, show_alert: bool = False\n"
        ") -> None:\n"
        '    """Answer a button tap; a stale or already-answered tap must never abort the flow."""\n'
        "    try:\n"
        "        await callback.answer(text, show_alert=show_alert)\n"
        "    except TelegramAPIError as exc:\n"
        '        log.info("callback answer failed: %s", exc)\n'
        "\n"
        "\n"
        "async def _safe_reply(message: Message, text: str) -> None:\n"
        '    """Reply to the tapped message without failing when the user blocked the bot."""\n'
        "    try:\n"
        "        await message.answer(text, link_preview_options=NO_PREVIEW)\n"
        "    except TelegramAPIError as exc:\n"
        '        log.info("could not reply to chat %s: %s", message.chat.id, exc)'
    )
    s = sub(s, old_head, new_head)

    old_edit = (
        "        else:\n"
        "            raise\n"
        "    await state.adopt_list_message(message.chat.id, message.message_id)"
    )
    new_edit = (
        "        else:\n"
        "            raise\n"
        "    except TelegramAPIError as exc:\n"
        '        log.info("could not edit list screen chat=%s: %s", message.chat.id, exc)\n'
        "        return\n"
        "    await state.adopt_list_message(message.chat.id, message.message_id)"
    )
    s = sub(s, old_edit, new_edit)
    p.write_text(s, encoding="utf-8")


if __name__ == "__main__":
    patch_db()
    patch_user()
    print("patched ok")
