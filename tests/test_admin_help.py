import unittest

from aiogram import Bot

from app.config import Settings
from app.db import Database
from app.gate import AllowAllGate
from app.handlers.admin import admin_help_text, build_admin_router
from app.main import ADMIN_COMMANDS
from app.state import AppState


class AdminHelpTest(unittest.TestCase):
    def test_help_lists_delepe(self) -> None:
        text = admin_help_text()
        self.assertIn("/delepe", text)
        self.assertIn("رقم_المسلسل رقم_الحلقة", text)
        self.assertNotIn("مصغّرة", text)
        self.assertNotIn("/skip", text)

    def test_admin_command_menu_has_delepe(self) -> None:
        commands = {c.command for c in ADMIN_COMMANDS}
        self.assertIn("delepe", commands)

    def test_router_registers_delepe_handler(self) -> None:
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
        state = AppState(
            settings=settings,
            db=Database(":memory:"),
            bot=Bot(token=settings.bot_token),
            gate=AllowAllGate(),
        )
        router = build_admin_router(state)
        names = {handler.callback.__name__ for handler in router.message.handlers}
        self.assertIn("cmd_delepe", names)


if __name__ == "__main__":
    unittest.main()
