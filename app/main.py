from __future__ import annotations

import asyncio
import hmac
import logging
from contextlib import asynccontextmanager

import uvicorn
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.types import BotCommand, BotCommandScopeChat, Update
from fastapi import FastAPI, Request, Response

from . import adflow, miniapp
from .config import Settings
from .db import Database
from .gate import AllowAllGate
from .guards import PrivateChatsOnly
from .handlers.admin import build_admin_router
from .handlers.admin_tags import build_admin_tag_router
from .handlers.channel import build_channel_router
from .handlers.posters import build_posters_router
from .handlers.support import build_support_router
from .handlers.user import build_user_router
from .scheduler import cleanup_expired, scheduler_loop
from .state import AppState

log = logging.getLogger(__name__)

ADMIN_COMMANDS = [
    BotCommand(command="addseries", description="إضافة مسلسل جديد"),
    BotCommand(command="listseries", description="عرض المسلسلات"),
    BotCommand(command="addep", description="إضافة حلقة يدويًا"),
    BotCommand(command="delepe", description="حذف حلقة"),
    BotCommand(command="toggleseries", description="إظهار/إخفاء مسلسل"),
    BotCommand(command="delseries", description="حذف مسلسل"),
    BotCommand(command="setchannel", description="ربط قناة الحلقات"),
    BotCommand(command="setstartpic", description="صورة /start"),
    BotCommand(command="setposter", description="بوستر مسلسل"),
    BotCommand(command="cleanup", description="حذف الحلقات المنتهية"),
    BotCommand(command="support", description="رسائل الدعم الجديدة"),
    BotCommand(command="admin", description="أوامر الإدارة"),
    BotCommand(command="id", description="معرفاتك"),
]


def build_dispatcher(state: AppState) -> Dispatcher:
    dp = Dispatcher()
    # Messages and button taps are served in private chats only: anything said in
    # a group, supergroup or channel is dropped before any router sees it, with
    # no reply and nothing saved. Channel posts are handled separately by the
    # channel router, which only accepts the linked CHANNEL_ID.
    private_only = PrivateChatsOnly()
    dp.message.outer_middleware(private_only)
    dp.callback_query.outer_middleware(private_only)
    dp.include_router(build_support_router(state))
    dp.include_router(build_admin_tag_router(state))
    dp.include_router(build_admin_router(state))
    dp.include_router(build_posters_router(state))
    dp.include_router(build_user_router(state))
    dp.include_router(build_channel_router(state))
    return dp


async def _on_startup(state: AppState, dp: Dispatcher) -> None:
    settings = state.settings
    me = await state.bot.get_me()
    log.info(
        "Started as @%s (id=%s), mode=%s, database=%s",
        me.username,
        me.id,
        settings.bot_mode,
        state.db.backend,
    )

    try:
        await state.bot.set_my_commands(
            [
                BotCommand(command="start", description="القائمة الرئيسية"),
            ]
        )
    except TelegramAPIError as exc:
        log.warning("set_my_commands failed: %s", exc)

    for admin_id in settings.admin_ids:
        try:
            await state.bot.set_my_commands(
                ADMIN_COMMANDS, scope=BotCommandScopeChat(chat_id=admin_id)
            )
        except TelegramAPIError as exc:
            log.warning("set admin commands failed for %s: %s", admin_id, exc)

    async def boot_cleanup() -> None:
        await asyncio.sleep(3)
        try:
            await cleanup_expired(state)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("startup cleanup failed")

    state.track_task(boot_cleanup())
    state.track_task(scheduler_loop(state))

    if settings.bot_mode == "webhook":
        if not settings.webhook_base_url:
            raise RuntimeError(
                "WEBHOOK_BASE_URL is required when BOT_MODE=webhook"
            )
        url = settings.webhook_base_url + settings.webhook_path
        await state.bot.set_webhook(
            url=url,
            secret_token=settings.webhook_secret or None,
            allowed_updates=dp.resolve_used_update_types(),
            drop_pending_updates=False,
        )
        log.info("Webhook set to %s", url)
    else:
        state.track_task(
            dp.start_polling(
                state.bot,
                allowed_updates=dp.resolve_used_update_types(),
                handle_signals=False,
            )
        )


async def _on_shutdown(state: AppState, dp: Dispatcher) -> None:
    try:
        await state.shutdown_tasks()
    finally:
        await state.bot.session.close()
        await state.db.close()


def create_app(state: AppState, dp: Dispatcher) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await state.db.connect()
        await adflow.ensure_table(state)
        await _on_startup(state, dp)
        try:
            yield
        finally:
            await _on_shutdown(state, dp)

    app = FastAPI(title="SeriesTV Bot", lifespan=lifespan, docs_url=None, redoc_url=None)

    @app.get("/healthz")
    async def healthz() -> dict[str, bool]:
        return {"ok": True}

    adflow.register_routes(app, state)
    miniapp.register_routes(app)

    @app.get("/reward")
    async def reward(userid: str = "") -> dict[str, bool]:
        """AdsGram's optional server callback: acknowledge the reward event.

        AdsGram calls this URL with the Telegram id in place of [userId].
        Delivery itself is gated by the Mini App's own token, so this endpoint
        only records the event and answers OK.
        """
        log.info("adsgram reward callback userid=%s", userid)
        return {"ok": True}

    @app.get("/")
    async def root() -> dict[str, str]:
        return {"service": "seriestv-bot", "status": "ok"}

    @app.post(state.settings.webhook_path)
    async def telegram_webhook(request: Request) -> Response:
        if state.settings.bot_mode != "webhook":
            return Response(status_code=404)
        if state.settings.webhook_secret:
            header = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
            if not hmac.compare_digest(header, state.settings.webhook_secret):
                return Response(status_code=403)
        try:
            data = await request.json()
        except Exception:
            return Response(status_code=400)
        try:
            update = Update.model_validate(data, context={"bot": state.bot})
            await dp.feed_update(state.bot, update)
        except Exception:
            log.exception("failed to process telegram update")
        return Response(status_code=200)

    return app


def main() -> None:
    settings = Settings.from_env()
    logging.basicConfig(
        level=getattr(logging, settings.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    if not settings.bot_token:
        raise SystemExit("BOT_TOKEN is missing. Copy .env.example to .env and fill it.")
    if not settings.admin_ids:
        log.warning("ADMIN_IDs is empty: admin commands are disabled.")

    db = Database(settings.database_path, settings.database_url)
    log.info("Database backend: %s", db.backend)
    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    state = AppState(settings=settings, db=db, bot=bot, gate=AllowAllGate())
    dp = build_dispatcher(state)
    app = create_app(state, dp)

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=settings.port,
        log_level=settings.log_level.lower(),
        access_log=False,
    )


if __name__ == "__main__":
    main()
