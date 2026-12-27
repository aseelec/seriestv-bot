import asyncio
import json
import os
import urllib.request

from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.tl.functions.messages import GetBotCallbackAnswerRequest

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
        data = None
        for row in card.reply_markup.rows:
            for b in row.buttons:
                if "التالي" in b.text or "السابق" in b.text:
                    data = b.data
                    print("button", b.text, "data=", data, flush=True)
        if data is None:
            print("no nav button", flush=True)
            return
        ans = await client(GetBotCallbackAnswerRequest(peer=entity, msg_id=card.id, data=data))
        print("ANSWER message=", getattr(ans, "message", None), "alert=", getattr(ans, "alert", None), "url=", getattr(ans, "url", None), flush=True)
        await asyncio.sleep(3)
        card2 = await client.get_messages(entity, ids=card.id)
        rows = []
        if card2 and card2.reply_markup:
            for row in card2.reply_markup.rows:
                rows.append([b.text for b in row.buttons][:6])
        print("CARD NOW", rows[:2], flush=True)
    finally:
        await client.disconnect()


asyncio.run(main())
