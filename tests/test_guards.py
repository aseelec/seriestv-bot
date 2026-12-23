from __future__ import annotations

import unittest
from types import SimpleNamespace

from app.guards import chat_type_of, is_private_event


def _message(chat_type: str) -> SimpleNamespace:
    return SimpleNamespace(chat=SimpleNamespace(type=chat_type))


def _callback(chat_type: str | None) -> SimpleNamespace:
    message = None if chat_type is None else _message(chat_type)
    return SimpleNamespace(message=message)


class GuardTests(unittest.TestCase):
    def test_private_message_allowed(self) -> None:
        self.assertTrue(is_private_event(_message("private")))

    def test_group_message_blocked(self) -> None:
        self.assertFalse(is_private_event(_message("group")))
        self.assertFalse(is_private_event(_message("supergroup")))

    def test_channel_post_blocked(self) -> None:
        self.assertFalse(is_private_event(_message("channel")))

    def test_private_callback_allowed(self) -> None:
        self.assertTrue(is_private_event(_callback("private")))

    def test_group_callback_blocked(self) -> None:
        self.assertFalse(is_private_event(_callback("group")))
        self.assertFalse(is_private_event(_callback("supergroup")))

    def test_callback_without_message_blocked(self) -> None:
        self.assertFalse(is_private_event(_callback(None)))
        self.assertIsNone(chat_type_of(_callback(None)))


if __name__ == "__main__":
    unittest.main()
