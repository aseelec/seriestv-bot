import asyncio
import json
import os
import re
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
NEXT = "التالي"
Q4 = re.compile(r"(\d{3,4})\s*p", re.I)


def render_get_env(key: str) -> str:
    req = urllib.request.Request(
        f"{BASE}/services/{SVC}/env-vars/{key}",
        headers={"Authorization": "Bearer " + RENDER_KEY, "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.load(resp)
    return str(data.get("value") or "")


def dump(msg) -> str:
    parts = []
    if msg.raw_text:
        parts.append("TEXT: " + msg.raw_text.replace("\n", " | ")[:200])
    if getattr(msg, "media", None):
        parts.append("MEDIA: " + type(msg.media).__name__)
        f = getattr(msg, "file", None)
        if f:
            parts.append(f"FILE {f.name} {f.size} {f.mime_type}")
    if msg.reply_markup and getattr(msg.reply_markup, "rows", None):
        for row in msg.reply_markup.rows:
            parts.append("ROW: " + " || ".join(getattr(b, 'text', '') for b in row.buttons))
    return f"[{msg.id}] " + " / ".join(parts)


def button_texts(msg):
    out = []
    if msg.reply_markup and getattr(msg.reply_markup, "rows", None):
        for row in msg.reply_markup.rows:
            for b in row.buttons:
                out.append(getattr(b, "text", ""))
    return out


def pick_4xx(texts):
    for t in texts:
        m = Q4.search(t)
        if m:
            n = int(m.group(1))
            if 400 <= n < 500:
                return t
    return None


async def find_episode_msg(client, entity, start_msg, ep: str):
    msg = start_msg
    for _ in range(6):
        if ep in button_texts(msg):
            return msg
        if not any(NEXT in t for t in button_texts(msg)):
            return None
        await msg.click(text=NEXT)
        await asyncio.sleep(3)
        msg = await client.get_messages(entity, ids=msg.id)
    return msg if ep in button_texts(msg) else None


async def main() -> None:
    action = (os.environ.get("ACTION") or "probe").strip().lower()
    series = (os.environ.get("SERIES") or "").strip()
    first_ep = (os.environ.get("FIRST_EP") or "").strip()
    last_ep = (os.environ.get("LAST_EP") or first_ep).strip()
    client = TelegramClient(StringSession(render_get_env("TG_SESSION")), API_ID, API_HASH)
    await client.connect()
    try:
        me = await client.get_me()
        print("logged in as", me.username, me.id)
        entity = await client.get_entity(WYAY)
        await client.send_message(entity, "/start " + series)
        await asyncio.sleep(6)
        msgs = await client.get_messages(entity, limit=6)
        card = None
        for m in msgs:
            if any(NEXT in t for t in button_texts(m)):
                card = m
        if not card:
            print("no card found")
            return
        print("card", card.id)
        for ep in range(int(first_ep), int(last_ep) - 1, -1):
            emsg = await find_episode_msg(client, entity, card, str(ep))
            if not emsg:
                print("ep", ep, "not found")
                continue
            await emsg.click(text=str(ep))
            await asyncio.sleep(4)
            qmsg = None
            for m in await client.get_messages(entity, limit=3):
                if pick_4xx(button_texts(m)):
                    qmsg = m
                    break
            if not qmsg:
                print("ep", ep, "no quality msg")
                continue
            qlabel = pick_4xx(button_texts(qmsg))
            print("ep", ep, "quality", qlabel)
            await qmsg.click(text=qlabel)
            await asyncio.sleep(25)
            fresh = await client.get_messages(entity, limit=4)
            files = []
            for m in fresh:
                print("GEN", ep, dump(m))
                if getattr(m, "media", None) and getattr(m, "file", None) and (
                    m.file.mime_type or ""
                ).startswith("video"):
                    files.append(m)
            if action == "run" and files:
                bot = await client.get_entity(OUR_BOT)
                res = await client.forward_messages(bot, [m.id for m in files])
                print("FORWARDED", ep, len(files), "->", res.id if not isinstance(res, list) else [r.id for r in res])
            elif action == "probe_q":
                break
    finally:
        await client.disconnect()


asyncio.run(main())
