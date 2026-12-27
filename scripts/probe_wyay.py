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


def render_get_env(key: str) -> str:
    req = urllib.request.Request(
        f"{BASE}/services/{SVC}/env-vars/{key}",
        headers={"Authorization": "Bearer " + RENDER_KEY, "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.load(resp)
    return str(data.get("value") or "")


def dump(msg):
    rows = []
    if msg and msg.reply_markup:
        for row in msg.reply_markup.rows:
            rows.append([getattr(b, "text", "") for b in row.buttons])
    return rows


async def main():
    series = os.environ.get("SERIES_ID") or "ahla-naseeb"
    client = TelegramClient(StringSession(render_get_env("TG_SESSION")), API_ID, API_HASH)
    await client.connect()
    try:
        entity = await client.get_entity(WYAY)
        await client.send_message(entity, "/start " + series)
        await asyncio.sleep(6)
        card = None
        for m in await client.get_messages(entity, limit=4):
            if m.reply_markup:
                card = m
                break
        print("START", card.id if card else None, dump(card), flush=True)
        for i in range(3):
            if card is None:
                break
            try:
                await card.click(text="التالي")
                print("clicked", i, flush=True)
            except Exception as exc:  # noqa: BLE001
                print("click error", type(exc).__name__, str(exc)[:120], flush=True)
            await asyncio.sleep(8)
            for m in await client.get_messages(entity, limit=3):
                print("after", i, "MSG", m.id, dump(m), flush=True)
    finally:
        await client.disconnect()


asyncio.run(main())
