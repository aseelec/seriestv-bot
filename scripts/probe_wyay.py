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
    series = os.environ.get("SERIES_ID") or "hob-aswad"
    client = TelegramClient(StringSession(render_get_env("TG_SESSION")), API_ID, API_HASH)
    await client.connect()
    try:
        entity = await client.get_entity(WYAY)
        await client.send_message(entity, "/start " + series)
        card = None
        for _ in range(12):
            await asyncio.sleep(0.7)
            msgs = await client.get_messages(entity, limit=3)
            for m in msgs:
                if m.reply_markup:
                    card = m
                    break
            if card is not None:
                break
        if card is None:
            print("no card", flush=True)
            return
        print("CARD", card.id, dump(card)[0], flush=True)
        await card.click(text="التالي")
        print("clicked immediately", flush=True)
        for i in range(4):
            await asyncio.sleep(2)
            got = None
            for m in await client.get_messages(entity, limit=3):
                if m.reply_markup:
                    got = m
                    break
            if got is not None:
                print("AFTER", i, got.id, dump(got)[0], flush=True)
    finally:
        await client.disconnect()


asyncio.run(main())
