import asyncio
import json
import os
import urllib.request

from telethon import TelegramClient
from telethon.sessions import StringSession

API_ID = int(os.environ["TG_API_ID"].strip())
API_HASH = os.environ["TG_API_HASH"].strip()
RENDER_KEY = os.environ.get("RENDER_API_KEY", "").strip()
SVC = "srv-dclfh4e1egvs73bnnk2g"
BASE = "https://api.render.com/v1"
WYAY = "WyayTvApp"
OUR_BOT = "Seriestv_Facebook_bot"


def render_get_env(key: str) -> str:
    req = urllib.request.Request(
        f"{BASE}/services/{SVC}/env-vars/{key}",
        headers={"Authorization": "Bearer " + RENDER_KEY, "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.load(resp)
    return str(data.get("value") or "")


def dump(msg) -> str:
    rows = []
    if msg.raw_text:
        rows.append("TEXT: " + msg.raw_text.replace("\n", " | ")[:400])
    if msg.reply_markup and getattr(msg.reply_markup, "rows", None):
        for row in msg.reply_markup.rows:
            labels = []
            for b in row.buttons:
                labels.append(getattr(b, "text", ""))
            rows.append("ROW: " + " || ".join(labels))
    return f"[{msg.id}] " + " / ".join(rows)


async def main() -> None:
    action = (os.environ.get("ACTION") or "probe").strip().lower()
    series = (os.environ.get("SERIES") or "").strip()
    client = TelegramClient(StringSession(render_get_env("TG_SESSION")), API_ID, API_HASH)
    await client.connect()
    try:
        me = await client.get_me()
        print("logged in as", me.username, me.id)
        entity = await client.get_entity(WYAY)
        await client.send_message(entity, "/start " + series)
        print("sent /start", series)
        await asyncio.sleep(8)
        msgs = await client.get_messages(entity, limit=8)
        for m in reversed(msgs):
            print(dump(m))
    finally:
        await client.disconnect()


asyncio.run(main())
