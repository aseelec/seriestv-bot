#!/usr/bin/env python3
"""Print Telegram channel chat ids found in pending updates.

Reads getUpdates (channel_post, my_chat_member, ...) and calls getChat for each
chat seen. Never prints the token.
"""

from __future__ import annotations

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
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        print("BOT_TOKEN is missing", file=sys.stderr)
        return 2

    updates = call(
        token,
        "getUpdates",
        {
            "timeout": 0,
            "limit": 100,
            "allowed_updates": json.dumps(
                [
                    "channel_post",
                    "edited_channel_post",
                    "message",
                    "my_chat_member",
                    "chat_member",
                ]
            ),
        },
    )
    if not updates.get("ok"):
        print("getUpdates failed:", updates)
        return 1

    items = updates.get("result", [])
    print(f"updates: {len(items)}")

    seen: dict[int, dict] = {}
    for update in items:
        for key in (
            "channel_post",
            "edited_channel_post",
            "message",
            "my_chat_member",
            "chat_member",
        ):
            obj = update.get(key)
            if not obj:
                continue
            chat = obj.get("chat") or {}
            cid = chat.get("id")
            if cid is None:
                continue
            seen.setdefault(
                cid,
                {
                    "type": chat.get("type"),
                    "title": chat.get("title"),
                    "username": chat.get("username"),
                    "via": key,
                },
            )

    for cid, info in seen.items():
        try:
            chat = call(token, "getChat", {"chat_id": cid})
            if chat.get("ok"):
                res = chat.get("result") or {}
                info.update(
                    {
                        "type": res.get("type"),
                        "title": res.get("title"),
                        "username": res.get("username"),
                    }
                )
            else:
                print(f"getChat {cid} not ok: {chat.get('description')}")
        except Exception as exc:  # noqa: BLE001
            print(f"getChat {cid} failed: {exc}")
        print(
            f"chat_id={cid} type={info.get('type')} "
            f"title={info.get('title')!r} username={info.get('username')!r} "
            f"via={info.get('via')}"
        )

    if not seen:
        print("no chats in pending updates")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
