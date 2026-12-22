#!/usr/bin/env python3
"""Quick Telegram Bot API check using BOT_TOKEN from the environment.

Calls getMe and getUpdates; optionally sends a test message when a chat id is
given (--chat-id). Never prints the token.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.parse
import urllib.request


def call(token: str, method: str, params: dict | None = None) -> dict:
    query = urllib.parse.urlencode(params or {})
    url = f"https://api.telegram.org/bot{token}/{method}"
    if query:
        url += "?" + query
    with urllib.request.urlopen(url, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--chat-id", default=os.getenv("TEST_CHAT_ID", "").strip())
    parser.add_argument("--text", default="تجربة: بوت Series TV شغال ✅")
    args = parser.parse_args()

    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        print("BOT_TOKEN is missing", file=sys.stderr)
        return 2

    me = call(token, "getMe")
    if not me.get("ok"):
        print("getMe failed:", me)
        return 1
    result = me["result"]
    print(f"getMe ok: @{result.get('username')} (id={result.get('id')})")

    updates = call(token, "getUpdates", {"timeout": 0})
    pending = len(updates.get("result", [])) if updates.get("ok") else -1
    print(f"getUpdates ok: {updates.get('ok')} pending={pending}")

    if args.chat_id:
        sent = call(
            token,
            "sendMessage",
            {"chat_id": args.chat_id, "text": args.text},
        )
        if sent.get("ok"):
            print(f"sendMessage ok: message_id={sent['result']['message_id']}")
        else:
            print("sendMessage failed:", sent)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
