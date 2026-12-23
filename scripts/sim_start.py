import asyncio
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

RECORD = []


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        path = urlparse(self.path).path
        method = path.rsplit("/", 1)[-1]
        n = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(n) if n else b""
        RECORD.append((method, raw.decode("utf-8", "ignore")[:2000]))
        if method == "getMe":
            result = {"id": 8950053400, "is_bot": True, "first_name": "Series TV", "username": "Seriestv_Facebook_bot"}
        elif method == "sendMessage":
            result = {"message_id": 100 + len(RECORD), "date": int(time.time()), "chat": {"id": 111, "type": "private"}, "text": "x"}
        elif method in ("sendVideo", "copyMessage"):
            result = {"message_id": 500 + len(RECORD), "date": int(time.time()), "chat": {"id": 111, "type": "private"}}
        else:
            result = True
        body = json.dumps({"ok": True, "result": result}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


async def main():
    srv = ThreadingHTTPServer(("127.0.0.1", 8099), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    os.environ.setdefault("BOT_TOKEN", "123:abc")
    os.environ.setdefault("ADMIN_IDs", "999")
    os.environ.setdefault("CHANNEL_ID", "-100123")
    os.environ.setdefault("DATABASE_PATH", "/tmp/sim.db")
    os.environ.pop("DATABASE_URL", None)
    if os.path.exists("/tmp/sim.db"):
        os.remove("/tmp/sim.db")
    from app.config import Settings
    from app.db import Database
    from app.state import AppState
    from app.main import build_dispatcher
    from aiogram import Bot
    from aiogram.client.default import DefaultBotProperties
    from aiogram.enums import ParseMode
    from aiogram.client.session.aiohttp import AiohttpSession
    from aiogram.client.telegram import TelegramAPIServer
    from aiogram.types import Update

    settings = Settings.from_env()
    db = Database(settings.database_path)
    await db.connect()
    await db.create_series("حب اسود")
    await db.create_series("سكرة الحب")
    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        session=AiohttpSession(api=TelegramAPIServer.from_base("http://127.0.0.1:8099")),
    )
    state = AppState(settings=settings, db=db, bot=bot)
    dp = build_dispatcher(state)

    async def feed(user_id, text):
        upd = {
            "update_id": 1,
            "message": {
                "message_id": 1,
                "date": int(time.time()),
                "chat": {"id": user_id, "type": "private"},
                "from": {"id": user_id, "is_bot": False, "first_name": "H"},
                "text": text,
                "entities": [{"offset": 0, "length": len(text), "type": "bot_command"}],
            },
        }
        await dp.feed_update(bot, Update.model_validate(upd, context={"bot": bot}))

    await feed(111, "/start")
    await feed(999, "/start")
    await feed(111, "/catalog")
    for m, raw in RECORD:
        print("CALL", m, raw[:1000])
    await bot.session.close()
    await db.close()


asyncio.run(main())
