import unittest

from aiogram import Bot, Dispatcher

from app.config import Settings
from app.db import Database
from app.gate import AllowAllGate
from app.main import build_dispatcher
from app.state import AppState


class ImportsAndWiringTest(unittest.TestCase):
    def test_app_imports_and_dispatcher_builds(self) -> None:
        settings = Settings(
            bot_token="123456:TEST_TOKEN_abcdefghijklmnopqrstuvwxyz",
            default_channel_id=None,
            admin_ids=(1,),
            database_path=":memory:",
            episode_ttl_days=7,
            cleanup_hour=3,
            cleanup_minute=0,
            timezone="Africa/Khartoum",
            bot_mode="polling",
            webhook_base_url="",
            webhook_path="/telegram/webhook",
            webhook_secret="",
            port=8000,
            log_level="INFO",
        )
        bot = Bot(token=settings.bot_token)
        state = AppState(
            settings=settings,
            db=Database(":memory:"),
            bot=bot,
            gate=AllowAllGate(),
        )
        dispatcher = build_dispatcher(state)
        self.assertIsInstance(dispatcher, Dispatcher)


if __name__ == "__main__":
    unittest.main()
