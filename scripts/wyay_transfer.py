import asyncio
import json
import os
import re
import urllib.request

from telethon import TelegramClient
from telethon.errors import FloodWaitError
from telethon.sessions import StringSession

API_ID = int(os.environ["TG_API_ID"].strip())
API_HASH = os.environ["TG_API_HASH"].strip()
RENDER_KEY = os.environ.get("RENDER_API_KEY", "").strip()
SVC = "srv-dclfh4e1egvs73bnnk2g"
BASE = "https://api.render.com/v1"
WYAY = "WyayTvApp"
OUR_BOT = "Seriestv_Facebook_bot"
NEXT = "التالي"
BACK = "الحلقات"
QNUM = re.compile(r"(\d{3,4})\s*p", re.I)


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
    if msg and msg.reply_markup and getattr(msg.reply_markup, "rows", None):
        for row in msg.reply_markup.rows:
            for b in row.buttons:
                out.append(getattr(b, "text", ""))
    return out


def pick_quality(texts, want: str):
    for t in texts:
        m = QNUM.search(t)
        if not m:
            continue
        n = int(m.group(1))
        if want == "4xx" and 400 <= n < 500:
            return t
        if want.isdigit() and n == int(want):
            return t
    return None


async def find_card_with_ep(client, entity, ep: str, tries: int = 14, wait: int = 5):
    for _ in range(tries):
        for m in await client.get_messages(entity, limit=25):
            if ep in button_texts(m):
                return m
        await asyncio.sleep(wait)
    return None


async def back_to_episodes(client, entity) -> None:
    for _ in range(8):
        for m in await client.get_messages(entity, limit=6):
            if any(BACK in t for t in button_texts(m)):
                try:
                    await m.click(text=BACK)
                    print("back to episodes", flush=True)
                except Exception as exc:  # noqa: BLE001
                    print("back click failed:", type(exc).__name__, str(exc)[:80], flush=True)
                await asyncio.sleep(4)
                return
        await asyncio.sleep(3)
    print("no back button found", flush=True)


async def open_episode(client, entity, ep: int):
    emsg = await find_card_with_ep(client, entity, str(ep))
    if emsg is None:
        print("ep", ep, "no card has this episode", flush=True)
        return None
    try:
        await emsg.click(text=str(ep))
    except Exception as exc:  # noqa: BLE001
        print("ep", ep, "click failed:", type(exc).__name__, str(exc)[:80], flush=True)
        return None
    for _ in range(8):
        await asyncio.sleep(3)
        for m in await client.get_messages(entity, limit=4):
            if pick_quality(button_texts(m), "4xx") or pick_quality(button_texts(m), "720"):
                return m
    print("ep", ep, "no quality keyboard", flush=True)
    return None


async def pick_quality_video(client, entity, qmsg, ep: int, want: str):
    friend = await client.get_messages(entity, ids=qmsg.id)
    label = pick_quality(button_texts(friend), want)
    if not label:
        print("ep", ep, want, "quality button gone", flush=True)
        return None, None
    try:
        await friend.click(text=label)
    except Exception as exc:  # noqa: BLE001
        print("ep", ep, want, "quality click failed:", type(exc).__name__, str(exc)[:80], flush=True)
        return None, None
    marker = friend.id
    for _ in range(12):
        await asyncio.sleep(4)
        for m in await client.get_messages(entity, limit=6):
            if m.id <= marker:
                continue
            if getattr(m, "media", None) and getattr(m, "file", None):
                if (m.file.mime_type or "").startswith("video"):
                    print("GOT ep", ep, label, "->", m.id, flush=True)
                    return m.id, label
    print("ep", ep, label, "no video", flush=True)
    return None, None


async def main() -> None:
    series = (os.environ.get("SERIES") or "").strip()
    first_ep = (os.environ.get("FIRST_EP") or "").strip()
    last_ep = (os.environ.get("LAST_EP") or first_ep).strip()
    quals = [q.strip() for q in (os.environ.get("QUALITIES") or "4xx,720,1080").split(",") if q.strip()]
    spacing = int(os.environ.get("SPACING") or "8")
    max_items = int(os.environ.get("MAX_ITEMS") or "24")
    fwd_gap = int(os.environ.get("FWD_GAP") or "10")
    client = TelegramClient(StringSession(render_get_env("TG_SESSION")), API_ID, API_HASH)
    await client.connect()
    try:
        me = await client.get_me()
        print("logged in as", me.username, me.id, "qualities", quals, "max", max_items, flush=True)
        entity = await client.get_entity(WYAY)
        await client.send_message(entity, "/start " + series)
        await asyncio.sleep(5)
        bot = await client.get_entity(OUR_BOT)
        done = 0
        failed = []
        collected = []
        processed = 0
        stop = False
        for ep in range(int(first_ep), int(last_ep) - 1, -1):
            if stop:
                break
            qmsg = await open_episode(client, entity, ep)
            if qmsg is None:
                failed.extend(f"{ep}:{w}" for w in quals)
                processed += len(quals)
                if processed >= max_items:
                    stop = True
                continue
            for want in quals:
                if stop:
                    break
                ok = False
                for attempt in range(3):
                    try:
                        mid, label = await pick_quality_video(client, entity, qmsg, ep, want)
                        if mid is not None:
                            collected.append((ep, label, mid))
                            ok = True
                            break
                    except FloodWaitError as e:
                        wait = int(getattr(e, "seconds", 60)) + 15
                        print("ep", ep, want, "flood wait", wait, flush=True)
                        await asyncio.sleep(wait)
                    except Exception as exc:  # noqa: BLE001
                        print("ep", ep, want, "error:", type(exc).__name__, str(exc)[:100], flush=True)
                    await asyncio.sleep(3)
                if ok:
                    done += 1
                else:
                    failed.append(f"{ep}:{want}")
                processed += 1
                await asyncio.sleep(spacing)
            # رجوع واحد بعد الثلاث جودات
            await back_to_episodes(client, entity)
            await asyncio.sleep(4)
            if processed >= max_items:
                print("REST: stopping picks after", processed, "items", flush=True)
                stop = True
        print("PICKS done=", done, "failed=", failed, "collected=", len(collected), flush=True)
        for ep, label, mid in collected:
            try:
                m = await client.get_messages(entity, ids=mid)
                await client.forward_messages(bot, [m], from_peer=entity)
                print("FWD ep", ep, label, "->", mid, flush=True)
            except FloodWaitError as e:
                wait = int(getattr(e, "seconds", 60)) + 15
                print("fwd flood wait", wait, flush=True)
                await asyncio.sleep(wait)
                try:
                    m = await client.get_messages(entity, ids=mid)
                    await client.forward_messages(bot, [m], from_peer=entity)
                    print("FWD ep", ep, label, "->", mid, flush=True)
                except Exception as exc:  # noqa: BLE001
                    print("fwd failed ep", ep, type(exc).__name__, flush=True)
            except Exception as exc:  # noqa: BLE001
                print("fwd failed ep", ep, type(exc).__name__, str(exc)[:80], flush=True)
            await asyncio.sleep(fwd_gap)
        print("FINISHED forwarded=", len(collected), flush=True)
    finally:
        await client.disconnect()


asyncio.run(main())
