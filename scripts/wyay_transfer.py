import asyncio
import os
import re
import json
import urllib.request

from telethon import TelegramClient
from telethon.sessions import StringSession

API_ID = int(os.environ["TG_API_ID"].strip())
API_HASH = os.environ["TG_API_HASH"].strip()
RENDER_KEY = os.environ.get("RENDER_API_KEY", "").strip()
SVC = "srv-dclfh4e1egvs73bnnk2g"
BASE = "https://api.render.com/v1"
WYAY = "WyayTvApp"
NEXT = "التالي"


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
        rows.append("TEXT: " + msg.raw_text.replace("\n", " | ")[:300])
    if getattr(msg, "media", None):
        rows.append("MEDIA: " + type(msg.media).__name__)
    if msg.reply_markup and getattr(msg.reply_markup, "rows", None):
        for row in msg.reply_markup.rows:
            rows.append("ROW: " + " || ".join(getattr(b, 'text', '') for b in row.buttons))
    return f"[{msg.id}] " + " / ".join(rows)


def button_texts(msg):
    out = []
    if msg.reply_markup and getattr(msg.reply_markup, "rows", None):
        for row in msg.reply_markup.rows:
            for b in row.buttons:
                out.append(getattr(b, "text", ""))
    return out


async def main() -> None:
    action = (os.environ.get("ACTION") or "probe").strip().lower()
    series = (os.environ.get("SERIES") or "").strip()
    first_ep = (os.environ.get("FIRST_EP") or "").strip()
    client = TelegramClient(StringSession(render_get_env("TG_SESSION")), API_ID, API_HASH)
    await client.connect()
    try:
        me = await client.get_me()
        print("logged in as", me.username, me.id)
        entity = await client.get_entity(WYAY)
        await client.send_message(entity, "/start " + series)
        await asyncio.sleep(6)
        msgs = await client.get_messages(entity, limit=8)
        for m in reversed(msgs):
            print(dump(m))
        if action == "probe_ep" and first_ep:
            last = None
            for m in msgs:
                if first_ep in button_texts(m):
                    last = m
                    break
            if not last:
                for m in msgs:
                    if any("التالي" in t for t in button_texts(m)):
                        last = m
                if last:
                    for _ in range(3):
                        await last.click(text=NEXT)
                        await asyncio.sleep(3)
                        last = await client.get_messages(entity, ids=last.id)
                        print("AFTER NEXT:", dump(last))
                        if first_ep in button_texts(last):
                            break
            if last and first_ep in button_texts(last):
                await last.click(text=first_ep)
                await asyncio.sleep(5)
                fresh = await client.get_messages(entity, limit=4)
                for m in reversed(fresh):
                    print("EP REPLY", dump(m))
                    if getattr(m, "media", None):
                        f = getattr(m, "file", None)
                        if f:
                            print("FILE", f.name, f.size, f.mime_type)
            else:
                print("episode button not found")
    finally:
        await client.disconnect()


asyncio.run(main())
