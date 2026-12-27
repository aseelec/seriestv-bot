from __future__ import annotations

import html
import logging
import time
from datetime import datetime, timezone

from aiogram import Bot, F, Router
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter, Command, CommandObject, CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
)

from ..scheduler import cleanup_expired
from ..state import AppState
from ..utils import (
    DEFAULT_QUALITY,
    clean_caption,
    normalize_quality,
)

log = logging.getLogger(__name__)
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)

# Caps that keep /stats one short message (about 40 lines at most).
MAX_STATS_DOWNLOAD_SERIES_LINES = 10
MAX_STATS_SERIES_LINES = 10


def admin_help_text() -> str:
    return (
        "<b>أوامر الإدارة</b>\n"
        "<code>/addseries اسم المسلسل | وصف اختياري</code> — إضافة مسلسل\n"
        "<code>/listseries</code> — عرض المسلسلات وأرقامها وجوداتها\n"
        "<code>/toggleseries رقم</code> — إظهار/إخفاء مسلسل\n"
        "<code>/delseries رقم</code> — حذف مسلسل\n"
        "<code>/setchannel معرف القناة</code> — ربط قناة الحلقات (أو أرسل رسالة محوّلة من القناة)\n"
        "<code>/addep رقم_المسلسل رقم_الحلقة [1080|720|480] [عنوان]</code> — إضافة حلقة يدويًا بجودة اختيارية (الافتراضي 720) ثم أرسل الفيديو\n"
        "<code>/delepe رقم_المسلسل رقم_الحلقة [1080|720|480]</code> — حذف حلقة (أو جودة واحدة منها) من القاعدة ومسح رسالتها من القناة\n"
        "<code>/cleanup</code> — حذف الحلقات المنتهية الآن\n"
        "<code>/stats</code> — إحصاءات البوت والإعلانات\n"
        "<code>/id</code> — معرفك ومعرف المحادثة\n\n"
        "رفع الحلقة في المحادثة: أرسل رسالة فيها الوسم والجودة مثل <code>#s2e59 1080</code> ثم أرسل الفيديو بعدها "
        "(ولو مُعاد توجيهه) — يُسجَّل الحلقة 59 بجودة 1080. كرّر لكل جودة تحتاجها (1080 أو 720 أو 480).\n"
        "أو أعد توجيه الفيديو للبوت مباشرة — يُحفظ فورًا؛ لو الكابشن فيه وسم #s2e59 (أو #s2e59 720) يُستخدم، وإلا يُقرأ المسلسل ورقم الحلقة من كابشن الفيديو الأصلي، والجودة الافتراضية 720.\n"
        "في القناة: الكابشن <code>#s2e59</code> يسجّلها تلقائيًا للمسلسل 2 حلقة 59 بجودة 720 افتراضيًا. "
        "لتحديد الجودة أضف <code>1080p</code> أو <code>720p</code> أو <code>480p</code> في الكابشن (مثلًا <code>#s2e59 1080p</code>). "
        "و<code>#s2</code> يأخذ رقم الحلقة التالي. بدون رمز بيوصلك زر تختار منه المسلسل."
    )


def format_stats_message(
    stats: dict[str, int],
    deliveries: list[dict],
    subscriptions: list[dict],
    ad_counts: dict[str, int] | None = None,
) -> str:
    """Build the /stats message: totals, ad requests (Adexium), total
    downloads per series, and bell subscribers per series."""
    ad = ad_counts or {}
    lines = [
        "<b>الإحصاءات</b>",
        f"المستخدمون: {stats['users_total']} (اليوم {stats['users_today']})",
        f"المسلسلات: {stats['series_total']} (مفعّل {stats['series_active']})",
        f"الحلقات المتاحة: {stats['episodes_active']} "
        f"(محذوفة {stats['episodes_deleted']})",
        f"مرات الإرسال: {stats['deliveries_total']} (اليوم {stats['deliveries_today']})",
    ]

    shown = int(ad.get("adex_shown", 0) or 0)
    adsun_shown = int(ad.get("adsun_shown", 0) or 0)
    noad = int(ad.get("adex_noad", 0) or 0) + adsun_shown
    fail = int(ad.get("adex_fail", 0) or 0)
    lines.append("")
    lines.append("<b>إعلانات Adexium</b>")
    lines.append(f"الطلبات: {shown + noad + fail}")
    lines.append(f"ردّ بإعلان: {shown}")
    lines.append(f"ردّ بدون إعلان: {noad}")
    if fail:
        lines.append(f"أخطاء: {fail}")
    if adsun_shown:
        lines.append(f"AdsUn (بديل) بإعلان: {adsun_shown}")

    lines.append("")
    lines.append("<b>تحميلات كل مسلسل</b>")
    by_series: dict[int, dict] = {}
    for row in deliveries:
        series_id = int(row["series_id"])
        item = by_series.get(series_id)
        if item is None:
            item = {
                "series_id": series_id,
                "series_title": str(row["series_title"]),
                "deliveries": 0,
            }
            by_series[series_id] = item
        item["deliveries"] += int(row["deliveries"])

    ordered = sorted(
        by_series.values(),
        key=lambda item: (-item["deliveries"], item["series_id"]),
    )
    if not ordered:
        lines.append("ما في تحميلات بعد.")
    else:
        for item in ordered[:MAX_STATS_DOWNLOAD_SERIES_LINES]:
            lines.append(
                f"«{html.escape(str(item['series_title']))}»: "
                f"{int(item['deliveries'])} تحميل"
            )
        hidden = ordered[MAX_STATS_DOWNLOAD_SERIES_LINES:]
        if hidden:
            lines.append(
                f"و {len(hidden)} مسلسل ثاني "
                f"({sum(int(item['deliveries']) for item in hidden)} تحميل)."
            )

    lines.append("")
    lines.append("<b>مفعّلو الجرس 🔔</b>")
    if not subscriptions:
        lines.append("ما في مسلسلات.")
    else:
        for item in subscriptions[:MAX_STATS_SERIES_LINES]:
            lines.append(
                f"«{html.escape(str(item['series_title']))}»: "
                f"{int(item['subscribers'])}"
            )
        hidden_series = subscriptions[MAX_STATS_SERIES_LINES:]
        if hidden_series:
            lines.append(f"و {len(hidden_series)} مسلسل ثاني.")

    return "\n".join(lines)


class IsAdmin(BaseFilter):
    def __init__(self, admin_ids: tuple[int, ...]) -> None:
        self.admin_ids = set(admin_ids)

    async def __call__(self, *args, **kwargs) -> bool:
        user = kwargs.get("event_from_user")
        if user is None:
            for arg in args:
                user = getattr(arg, "from_user", None)
                if user is not None:
                    break
        return bool(user is not None and getattr(user, "id", None) in self.admin_ids)


def build_admin_router(state: AppState) -> Router:
    router = Router(name="admin")
    router.message.filter(IsAdmin(state.settings.admin_ids))
    router.callback_query.filter(IsAdmin(state.settings.admin_ids))

    @router.message(Command("admin", "help"))
    async def cmd_admin(message: Message) -> None:
        await message.answer(admin_help_text(), link_preview_options=NO_PREVIEW)

    @router.message(Command("id"))
    async def cmd_id(message: Message) -> None:
        lines = [
            f"معرفك: <code>{message.from_user.id}</code>",
            f"معرف المحادثة: <code>{message.chat.id}</code>",
        ]
        forward_chat = None
        if message.forward_from_chat is not None:
            forward_chat = message.forward_from_chat
        elif message.reply_to_message and message.reply_to_message.forward_from_chat:
            forward_chat = message.reply_to_message.forward_from_chat
        if forward_chat is not None:
            lines.append(
                f"معرف القناة: <code>{forward_chat.id}</code> "
                f"({html.escape(forward_chat.title or '')})"
            )
        await message.answer("\n".join(lines), link_preview_options=NO_PREVIEW)

    @router.message(Command("addseries"))
    async def cmd_addseries(message: Message, command: CommandObject) -> None:
        raw = (command.args or "").strip()
        if not raw:
            await message.answer(
                "الاستخدام: <code>/addseries اسم المسلسل | وصف اختياري</code>",
                link_preview_options=NO_PREVIEW,
            )
            return
        if "|" in raw:
            title, description = (part.strip() for part in raw.split("|", 1))
        else:
            title, description = raw, ""
        if not title:
            await message.answer("اسم المسلسل فارغ.", link_preview_options=NO_PREVIEW)
            return
        series_id = await state.db.create_series(title, description)
        await message.answer(
            f"تمت إضافة المسلسل <b>{html.escape(title)}</b> (ID: <code>{series_id}</code>)",
            link_preview_options=NO_PREVIEW,
        )

    @router.message(Command("listseries"))
    async def cmd_listseries(message: Message) -> None:
        series = await state.db.list_series(active_only=False)
        if not series:
            await message.answer(
                "ما في مسلسلات. أضف واحد بـ /addseries",
                link_preview_options=NO_PREVIEW,
            )
            return
        lines = []
        for item in series:
            status = "مفعّل" if item["is_active"] else "مخفي"
            qualities = await state.db.series_qualities(int(item["id"]))
            qualities_text = "، ".join(f"{q}p" for q in qualities) if qualities else "—"
            lines.append(
                f"<code>{item['id']}</code>. {html.escape(item['title'])} — "
                f"{item['active_episodes']} حلقة متاحة، الجودات: {qualities_text} ({status})"
            )
        await message.answer("\n".join(lines), link_preview_options=NO_PREVIEW)

    @router.message(Command("toggleseries"))
    async def cmd_toggleseries(message: Message, command: CommandObject) -> None:
        raw = (command.args or "").strip()
        if not raw.isdigit():
            await message.answer(
                "الاستخدام: <code>/toggleseries رقم_المسلسل</code>",
                link_preview_options=NO_PREVIEW,
            )
            return
        series = await state.db.get_series(int(raw))
        if not series:
            await message.answer("ما في مسلسل بهذا الرقم.", link_preview_options=NO_PREVIEW)
            return
        new_active = not bool(series["is_active"])
        await state.db.set_series_active(int(series["id"]), new_active)
        await message.answer(
            f"المسلسل <b>{html.escape(series['title'])}</b> صار "
            f"{'مفعّل' if new_active else 'مخفي'}.",
            link_preview_options=NO_PREVIEW,
        )

    @router.message(Command("delseries"))
    async def cmd_delseries(message: Message, command: CommandObject) -> None:
        raw = (command.args or "").strip()
        if not raw.isdigit():
            await message.answer(
                "الاستخدام: <code>/delseries رقم_المسلسل</code>",
                link_preview_options=NO_PREVIEW,
            )
            return
        series = await state.db.get_series(int(raw))
        if not series:
            await message.answer("ما في مسلسل بهذا الرقم.", link_preview_options=NO_PREVIEW)
            return
        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="نعم، احذف",
                        callback_data=f"del_series_yes:{series['id']}",
                    ),
                    InlineKeyboardButton(text="إلغاء", callback_data="del_series_no"),
                ]
            ]
        )
        await message.answer(
            f"حذف مسلسل «{html.escape(series['title'])}» وكل بيانات حلقاته من البوت؟ "
            "(ملفات الحلقات في القناة تبقى كما هي)",
            reply_markup=keyboard,
            link_preview_options=NO_PREVIEW,
        )

    @router.callback_query(F.data.startswith("del_series_yes:"))
    async def cb_del_series_yes(callback: CallbackQuery) -> None:
        try:
            series_id = int((callback.data or "").split(":", 1)[1])
        except (IndexError, ValueError):
            await callback.answer()
            return
        removed = await state.db.delete_series(series_id)
        await callback.answer("تم الحذف" if removed else "غير موجود")
        if isinstance(callback.message, Message):
            await callback.message.edit_text(
                "تم حذف المسلسل." if removed else "المسلسل غير موجود.",
                link_preview_options=NO_PREVIEW,
            )

    @router.callback_query(F.data == "del_series_no")
    async def cb_del_series_no(callback: CallbackQuery) -> None:
        await callback.answer("أُلغي")
        if isinstance(callback.message, Message):
            await callback.message.edit_text("تم الإلغاء.", link_preview_options=NO_PREVIEW)

    async def apply_channel(message: Message, target: str) -> None:
        target = target.strip()
        try:
            chat = await state.bot.get_chat(
                int(target) if target.lstrip("-").isdigit() else target
            )
        except (TelegramAPIError, ValueError) as exc:
            await message.answer(
                f"ما قدرت أصل للقناة: <code>{html.escape(str(exc))}</code>\n"
                "تأكد إن البوت مشرف في القناة وإن المعرف صحيح.",
                link_preview_options=NO_PREVIEW,
            )
            return
        if chat.type != ChatType.CHANNEL:
            await message.answer("هذا ليس قناة تيليجرام.", link_preview_options=NO_PREVIEW)
            return

        await state.db.set_setting("channel_id", str(chat.id))
        note = ""
        try:
            me = await state.bot.get_me()
            member = await state.bot.get_chat_member(chat.id, me.id)
            if member.status not in (
                ChatMemberStatus.ADMINISTRATOR,
                ChatMemberStatus.CREATOR,
            ):
                note = (
                    "\n⚠️ البوت ليس مشرفًا في القناة. أضفه مشرفًا (مع صلاحية حذف الرسائل) "
                    "ليستلم منشورات القناة ويحذف الحلقات القديمة."
                )
        except TelegramAPIError:
            note = "\n⚠️ ما قدرت أتحقق من صلاحيات البوت في القناة."

        await message.answer(
            f"تم ربط القناة: <b>{html.escape(chat.title or str(chat.id))}</b> "
            f"(<code>{chat.id}</code>){note}",
            link_preview_options=NO_PREVIEW,
        )

    @router.message(Command("setchannel"))
    async def cmd_setchannel(message: Message, command: CommandObject) -> None:
        raw = (command.args or "").strip()
        if not raw:
            state.pending_channel[message.from_user.id] = time.monotonic()
            await message.answer(
                "أرسل الآن رسالة محوّلة (Forward) من القناة، أو اكتب:\n"
                "<code>/setchannel -1001234567890</code>\n"
                "أو <code>/setchannel @channelusername</code>",
                link_preview_options=NO_PREVIEW,
            )
            return
        await apply_channel(message, raw)

    @router.message(Command("addep"))
    async def cmd_addep(message: Message, command: CommandObject) -> None:
        parts = (command.args or "").split(maxsplit=2)
        if len(parts) < 2 or not parts[0].isdigit() or not parts[1].isdigit():
            await message.answer(
                "الاستخدام: <code>/addep رقم_المسلسل رقم_الحلقة [1080|720|480] [عنوان]</code>\n"
                "وبعدها أرسل الفيديو في نفس المحادثة. الجودة الافتراضية 720.",
                link_preview_options=NO_PREVIEW,
            )
            return
        series_id, episode_number = int(parts[0]), int(parts[1])
        series = await state.db.get_series(series_id)
        if not series:
            await message.answer(
                "ما في مسلسل بهذا الرقم. شوف /listseries",
                link_preview_options=NO_PREVIEW,
            )
            return
        quality = DEFAULT_QUALITY
        title = ""
        if len(parts) > 2:
            rest = parts[2].strip()
            first, _, tail = rest.partition(" ")
            parsed = normalize_quality(first)
            if parsed is not None:
                quality = parsed
                title = tail.strip()
            else:
                title = rest
        state.pending_add[message.from_user.id] = {
            "series_id": series_id,
            "episode_number": episode_number,
            "quality": quality,
            "title": title,
        }
        await message.answer(
            f"أرسل الآن فيديو (أو ملف) الحلقة {episode_number} بجودة {quality}p من "
            f"«{html.escape(series['title'])}» في هذي المحادثة.",
            link_preview_options=NO_PREVIEW,
        )

    @router.message(Command("delepe"))
    async def cmd_delepe(message: Message, command: CommandObject) -> None:
        parts = (command.args or "").split()
        if len(parts) not in (2, 3) or not parts[0].isdigit() or not parts[1].isdigit():
            await message.answer(
                "الاستخدام: <code>/delepe رقم_المسلسل رقم_الحلقة [1080|720|480]</code>\n"
                "بدون جودة يحذف الحلقة بكل جوداتها.",
                link_preview_options=NO_PREVIEW,
            )
            return
        series_id, episode_number = int(parts[0]), int(parts[1])
        quality: str | None = None
        if len(parts) == 3:
            quality = normalize_quality(parts[2])
            if quality is None:
                await message.answer(
                    "الجودة لازم تكون 1080 أو 720 أو 480. مثال: <code>/delepe 2 59 1080</code>",
                    link_preview_options=NO_PREVIEW,
                )
                return
        series = await state.db.get_series(series_id)
        if not series:
            await message.answer(
                "ما في مسلسل بهذا الرقم. شوف /listseries",
                link_preview_options=NO_PREVIEW,
            )
            return
        episodes = await state.db.episodes_by_number(series_id, episode_number, quality)
        if not episodes:
            quality_note = f" بجودة {quality}p" if quality else ""
            await message.answer(
                f"ما في حلقة رقم {episode_number}{quality_note} في «{html.escape(series['title'])}».",
                link_preview_options=NO_PREVIEW,
            )
            return

        deleted_rows = 0
        total_deliveries = 0
        removed_from_channel = 0
        for episode in episodes:
            try:
                await state.bot.delete_message(
                    chat_id=int(episode["source_chat_id"]),
                    message_id=int(episode["source_message_id"]),
                )
                removed_from_channel += 1
            except TelegramAPIError as exc:
                log.info(
                    "could not delete episode message %s in %s: %s",
                    episode["source_message_id"],
                    episode["source_chat_id"],
                    exc,
                )
            result = await state.db.delete_episode(int(episode["id"]))
            deleted_rows += result["episodes"]
            total_deliveries += result["deliveries"]

        if quality:
            header = (
                f"تم حذف الحلقة {episode_number} بجودة {quality}p من "
                f"«{html.escape(series['title'])}»."
            )
        else:
            header = (
                f"تم حذف الحلقة {episode_number} من «{html.escape(series['title'])}» "
                f"({deleted_rows} جودة)."
            )
        if removed_from_channel == len(episodes):
            channel_line = f"رسائل القناة: انمسحت ({removed_from_channel}/{len(episodes)}) ✅"
        else:
            channel_line = (
                f"رسائل القناة: انمسح {removed_from_channel} من {len(episodes)} "
                "(الباقي محذوف أصلًا أو البوت ما عنده صلاحية الحذف)"
            )
        await message.answer(
            f"{header}\n{channel_line}\n"
            f"من القاعدة: {deleted_rows} صف، تسليمات محذوفة: {total_deliveries}.",
            link_preview_options=NO_PREVIEW,
        )

    @router.message(Command("cleanup"))
    async def cmd_cleanup(message: Message) -> None:
        result = await cleanup_expired(state)
        await message.answer(
            f"تم فحص الحلقات المنتهية: حذفت {result['deleted']} حلقة "
            f"({result['removed_from_channel']} من القناة).",
            link_preview_options=NO_PREVIEW,
        )

    @router.message(Command("stats"))
    async def cmd_stats(message: Message) -> None:
        local_now = datetime.now(state.settings.tz)
        today_start = (
            local_now.replace(hour=0, minute=0, second=0, microsecond=0)
            .astimezone(timezone.utc)
            .replace(microsecond=0)
            .isoformat()
        )
        stats = await state.db.stats(today_start)
        deliveries = await state.db.delivery_breakdown_by_episode()
        subscriptions = await state.db.subscription_counts()
        ad_counts: dict[str, int] = {}
        for key in ("adex_shown", "adsun_shown", "adex_noad", "adex_fail"):
            raw = await state.db.get_setting(key)
            try:
                ad_counts[key] = int(raw or 0)
            except (TypeError, ValueError):
                ad_counts[key] = 0
        await message.answer(
            format_stats_message(stats, deliveries, subscriptions, ad_counts),
            link_preview_options=NO_PREVIEW,
        )

    @router.message(F.video | F.document | F.animation | F.forward_from_chat)
    async def admin_media_or_forward(message: Message, bot: Bot) -> None:
        user_id = message.from_user.id if message.from_user else None
        if user_id is None:
            return

        # Link a channel from a forwarded post after /setchannel with no arguments.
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

    @router.callback_query(F.data.startswith("assign:"))
    async def cb_assign(callback: CallbackQuery) -> None:
        parts = (callback.data or "").split(":")
        if len(parts) != 3:
            await callback.answer()
            return
        try:
            pending_id, series_id = int(parts[1]), int(parts[2])
        except ValueError:
            await callback.answer()
            return

        pending = await state.db.get_pending_media(pending_id)
        if pending is None:
            await callback.answer("انتهت صلاحية الرسالة", show_alert=True)
            return
        series = await state.db.get_series(series_id)
        if series is None:
            await callback.answer("المسلسل غير موجود", show_alert=True)
            return

        episode_number = await state.db.next_episode_number(series_id)
        ttl = state.settings.episode_ttl_days
        episode = await state.db.add_episode(
            series_id=series_id,
            episode_number=episode_number,
            quality=DEFAULT_QUALITY,
            title=clean_caption(pending["caption"]),
            source_chat_id=int(pending["chat_id"]),
            source_message_id=int(pending["message_id"]),
            file_id=pending["file_id"],
            media_type=pending["media_type"],
            ttl_days=ttl,
        )
        await state.db.delete_pending_media(pending_id)
        await callback.answer("تمت الإضافة ✅")
        if isinstance(callback.message, Message):
            await callback.message.edit_text(
                f"تمت إضافة الحلقة {episode['episode_number']} بجودة {DEFAULT_QUALITY}p من "
                f"«{html.escape(series['title'])}» ✅\nتنحذف تلقائيًا بعد {ttl} أيام.",
                link_preview_options=NO_PREVIEW,
            )

    @router.message(
        F.chat.type == ChatType.PRIVATE, ~CommandStart(), ~Command("catalog")
    )
    async def admin_fallback(message: Message) -> None:
        """Reply to unmatched admin messages so commands never fail silently."""
        text = (message.text or "").strip()
        if not text:
            return
        await message.answer(
            "ما عرفت الأمر اللي كتبته. لرفع حلقة أرسل رسالة فيها الوسم والجودة "
            "(مثل <code>#s2e59 1080</code>) ثم أرسل الفيديو بعدها.\n"
            "لإضافة مسلسل اكتب: <code>/addseries اسم المسلسل | وصف اختياري</code>\n"
            "أو اكتب /admin لعرض كل الأوامر.",
            link_preview_options=NO_PREVIEW,
        )

    return router
