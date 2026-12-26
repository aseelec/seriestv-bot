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


async def fresh_card(client, entity, series):
    await client.send_message(entity, "/start " + series)
    await asyncio.sleep(5)
    for m in await client.get_messages(entity, limit=6):
        if any(NEXT in t for t in button_texts(m)):
            return m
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


async def wait_quality(client, entity, ep, tries=5):
    for _ in range(tries):
        await asyncio.sleep(3)
        for m in await client.get_messages(entity, limit=4):
            if pick_4xx(button_texts(m)):
                return m
    print("ep", ep, "no quality msg", flush=True)
    return None


async def main() -> None:
    series = (os.environ.get("SERIES") or "").strip()
    first_ep = (os.environ.get("FIRST_EP") or "").strip()
    last_ep = (os.environ.get("LAST_EP") or first_ep).strip()
    client = TelegramClient(StringSession(render_get_env("TG_SESSION")), API_ID, API_HASH)
    await client.connect()
    try:
        me = await client.get_me()
        print("logged in as", me.username, me.id, flush=True)
        entity = await client.get_entity(WYAY)
        bot = await client.get_entity(OUR_BOT)
        done = 0
        failed = []
        for ep in range(int(first_ep), int(last_ep) - 1, -1):
            try:
                card = await fresh_card(client, entity, series)
                if not card:
                    print("ep", ep, "no card", flush=True)
                    failed.append(ep)
                    continue
                emsg = await find_episode_msg(client, entity, card, str(ep))
                if not emsg:
                    print("ep", ep, "not found", flush=True)
                    failed.append(ep)
                    continue
                await emsg.click(text=str(ep))
                qmsg = await wait_quality(client, entity, ep)
                if not qmsg:
                    failed.append(ep)
                    continue
                qlabel = pick_4xx(button_texts(qmsg))
                await qmsg.click(text=qlabel)
                marker = qmsg.id
                files = []
                for _ in range(8):
                    await asyncio.sleep(4)
                    for m in await client.get_messages(entity, limit=5):
                        if m.id <= marker:
                            continue
                        if getattr(m, "media", None) and getattr(m, "file", None):
                            mt = m.file.mime_type or ""
                            if mt.startswith("video") and m.id not in [f.id for f in files]:
                                files.append(m)
                    if files:
                        break
                if not files:
                    print("ep", ep, "no video", flush=True)
                    failed.append(ep)
                    continue
                m = files[0]
                res = await client.forward_messages(bot, [m], from_peer=entity)
                print("DONE ep", ep, qlabel, "->", m.id, flush=True)
                done += 1
                await asyncio.sleep(4)
            except Exception as exc:  # noqa: BLE001
                print("ep", ep, "error:", type(exc).__name__, str(exc)[:120], flush=True)
                failed.append(ep)
                await asyncio.sleep(5)
        print("FINISHED done=", done, "failed=", failed, flush=True)
    finally:
        await client.disconnect()


asyncio.run(main())
