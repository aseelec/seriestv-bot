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


async def main():
    series = os.environ.get("SERIES_ID") or "hob-aswad"
    client = TelegramClient(StringSession(render_get_env("TG_SESSION")), API_ID, API_HASH)
    await client.connect()
    try:
        entity = await client.get_entity(WYAY)
        await client.send_message(entity, "/start " + series)
        await asyncio.sleep(5)
        card = None
        for m in await client.get_messages(entity, limit=3):
            if m.reply_markup:
                card = m
                break
        if card is None:
            print("no card", flush=True)
            return
        print("markup type", type(card.reply_markup).__name__, flush=True)
        for row in card.reply_markup.rows:
            for b in row.buttons:
                txt = getattr(b, "text", "")
                print("BTN", repr(txt), "cls=", type(b).__name__, "dict=", {k: (str(v)[:40]) for k, v in vars(b).items()}, flush=True)
    finally:
        await client.disconnect()


asyncio.run(main())
