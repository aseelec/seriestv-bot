from pathlib import Path


def patch(path: str, old: str, new: str) -> None:
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    if new.strip() and new.strip() in text:
        print("already patched:", path)
        return
    if old not in text:
        raise SystemExit(f"anchor missing in {path}: {old[:70]!r}")
    text = text.replace(old, new, 1)
    p.write_text(text, encoding="utf-8")
    print("patched:", path)


patch(
    "app/state.py",
    """    async def send_list_message(
        self,
        chat_id: int,
        text: str,
        reply_markup: InlineKeyboardMarkup | None = None,
    ) -> Message | None:
        \"\"\"Send a list / buttons message, replacing this chat's previous one.\"\"\"
        sent: Message | None = None
        for attempt in range(2):
            try:
                sent = await self.bot.send_message(
                    chat_id,
                    text,
                    reply_markup=reply_markup,
                    link_preview_options=NO_PREVIEW,
                )
""",
    """    async def send_list_message(
        self,
        chat_id: int,
        text: str,
        reply_markup: InlineKeyboardMarkup | None = None,
        photo: str | None = None,
    ) -> Message | None:
        \"\"\"Send a list / buttons message, replacing this chat's previous one.\"\"\"
        sent: Message | None = None
        for attempt in range(2):
            try:
                if photo:
                    sent = await self.bot.send_photo(
                        chat_id,
                        photo,
                        caption=text,
                        reply_markup=reply_markup,
                    )
                else:
                    sent = await self.bot.send_message(
                        chat_id,
                        text,
                        reply_markup=reply_markup,
                        link_preview_options=NO_PREVIEW,
                    )
""",
)

patch(
    "app/handlers/user.py",
    """        await state.send_list_message(
            message.chat.id,
            WELCOME_TEXT if welcome else "اختر مسلسل 👇",
            reply_markup=_series_keyboard(series),
        )
""",
    """        photo = None
        if welcome:
            photo = await state.db.get_setting("start_photo") or None
        await state.send_list_message(
            message.chat.id,
            WELCOME_TEXT if welcome else "اختر مسلسل 👇",
            reply_markup=_series_keyboard(series),
            photo=photo,
        )
""",
)

patch(
    "app/handlers/user.py",
    """        text, keyboard = await _series_screen(state, callback.from_user.id, series)
        await _safe_answer(callback)
        await _show_list_screen(state, callback, text, keyboard)
""",
    """        text, keyboard = await _series_screen(state, callback.from_user.id, series)
        await _safe_answer(callback)
        poster = await state.db.get_setting(f"poster:{series_id}") or None
        if poster:
            await state.send_list_message(
                callback.message.chat.id, text, reply_markup=keyboard, photo=poster
            )
            return
        await _show_list_screen(state, callback, text, keyboard)
""",
)

patch(
    "app/main.py",
    "from .handlers.channel import build_channel_router\n",
    "from .handlers.channel import build_channel_router\nfrom .handlers.posters import build_posters_router\n",
)

patch(
    "app/main.py",
    '    dp.include_router(build_admin_router(state))\n',
    '    dp.include_router(build_admin_router(state))\n    dp.include_router(build_posters_router(state))\n',
)

patch(
    "app/main.py",
    '    BotCommand(command="setchannel", description="ربط قناة الحلقات"),\n',
    '    BotCommand(command="setchannel", description="ربط قناة الحلقات"),\n    BotCommand(command="setstartpic", description="صورة /start"),\n    BotCommand(command="setposter", description="بوستر مسلسل"),\n',
)

print("all patches applied")
