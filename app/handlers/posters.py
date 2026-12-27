from __future__ import annotations

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from ..state import AppState
from .admin import IsAdmin


def _photo_id(message: Message) -> str | None:
    if message.photo:
        return message.photo[-1].file_id
    reply = message.reply_to_message
    if reply is not None and reply.photo:
        return reply.photo[-1].file_id
    return None


def _cmd_name(message: Message) -> str:
    text = (message.text or message.caption or "").strip()
    if not text:
        return ""
    first = text.split()[0]
    return first.split("@")[0].lower()


async def _is_setstartpic(message: Message) -> bool:
    return _cmd_name(message) == "/setstartpic"


async def _is_setposter(message: Message) -> bool:
    return _cmd_name(message) == "/setposter"


def build_posters_router(state: AppState) -> Router:
    router = Router(name="posters")
    router.message.filter(IsAdmin(state.settings.admin_ids))

    @router.message(_is_setstartpic)
    async def set_start_pic(message: Message) -> None:
        file_id = _photo_id(message)
        if not file_id:
            await message.answer("أرسل /setstartpic رادًا على صورة (أو مع صورة).")
            return
        await state.db.set_setting("start_photo", file_id)
        await message.answer("تم حفظ صورة /start ✅")

    @router.message(_is_setposter)
    async def set_series_poster(message: Message) -> None:
        parts = ((message.text or message.caption or "").strip()).split()
        if len(parts) < 2 or not parts[1].isdigit():
            await message.answer("الاستخدام: /setposter رقم_المسلسل رادًا على صورة")
            return
        series_id = int(parts[1])
        series = await state.db.get_series(series_id)
        if not series:
            await message.answer("ما في مسلسل بهذا الرقم")
            return
        file_id = _photo_id(message)
        if not file_id:
            await message.answer("رُد على الصورة بنفس الأمر.")
            return
        await state.db.set_setting(f"poster:{series_id}", file_id)
        await message.answer(f"تم حفظ بوستر «{series['title']}» ✅")

    return router
