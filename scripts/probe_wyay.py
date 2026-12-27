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


async def show(client, entity, tag):
    msgs = await client.get_messages(entity, limit=4)
    for m in msgs:
        if m.reply_markup:
            print(tag, "MSG", m.id, "buttons:", dump(m), flush=True)
            return m
    print(tag, "no buttons", flush=True)
    return None


async def main():
    series = os.environ.get("SERIES_ID") or "ahla-naseeb"
    client = TelegramClient(StringSession(render_get_env("TG_SESSION")), API_ID, API_HASH)
    await client.connect()
    try:
        entity = await client.get_entity(WYAY)
        await client.send_message(entity, "/start " + series)
        await asyncio.sleep(6)
        msg = await show(client, entity, "START")
        for i in range(6):
            if msg is None:
                break
            nxt = None
            for row in msg.reply_markup.rows:
                for b in row.buttons:
                    if "التالي" in (b.text or ""):
                        nxt = b
            if nxt is None:
                print("no NEXT on page", i, flush=True)
                break
            try:
                res = await msg.click(data=nxt.data)
                print("click", i, "->", type(res).__name__ if res else None, flush=True)
            except Exception as exc:  # noqa: BLE001
                print("click error", i, type(exc).__name__, str(exc)[:120], flush=True)
            await asyncio.sleep(6)
            latest = await client.get_messages(entity, limit=4)
            shown = None
            for m in latest:
                if m.reply_markup:
                    print("PAGE", i + 1, "MSG", m.id, "buttons:", dump(m), flush=True)
                    shown = m
                    break
            if shown is None:
                print("PAGE", i + 1, "no buttons", flush=True)
                break
            msg = shown
    finally:
        await client.disconnect()


asyncio.run(main())
