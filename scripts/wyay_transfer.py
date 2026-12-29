import asyncio
import json
import os
import re
import urllib.request

from telethon import TelegramClient
from telethon.errors import FloodWaitError
from telethon.sessions import StringSession
from telethon.tl.functions.messages import GetBotCallbackAnswerRequest

API_ID = int(os.environ["TG_API_ID"].strip())
API_HASH = os.environ["TG_API_HASH"].strip()
RENDER_KEY = os.environ.get("RENDER_API_KEY", "").strip()
SVC = "srv-dclfh4e1egvs73bnnk2g"
BASE = "https://api.render.com/v1"
WYAY = "WyayTvApp"
OUR_BOT = "Seriestv_Facebook_bot"
QNUM = re.compile(r"(\d{3,4})\s*p", re.I)


def render_get_env(key: str) -> str:
    req = urllib.request.Request(
        f"{BASE}/services/{SVC}/env-vars/{key}",
        headers={"Authorization": "Bearer " + RENDER_KEY, "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.load(resp)
    return str(data.get("value") or "")


def buttons(msg):
    out = []
    rm = getattr(msg, "reply_markup", None)
    rows = getattr(rm, "rows", None) or []
    for row in rows:
        for b in row.buttons:
            data = getattr(b, "data", None)
            if data is None:
                t = getattr(b, "type", None)
                data = getattr(t, "data", None)
            out.append((getattr(b, "text", ""), data))
    return out


def texts(msg):
    return [t for t, _ in buttons(msg)]


def data_for(msg, want):
    if msg is None:
        return None
    for t, d in buttons(msg):
        if t.strip() == want and d:
            return d
    for t, d in buttons(msg):
        if want in t and d:
            return d
    return None


def quality_label(msg, want: str):
    if msg is None:
        return None, None
    for t, d in buttons(msg):
        m = QNUM.search(t)
        if not m or not d:
            continue
        n = int(m.group(1))
        if want == "4xx" and 400 <= n < 500:
            return t, d
        if want.isdigit() and n == int(want):
            return t, d
    return None, None


async def press(client, entity, msg_id, data):
    try:
        await client(GetBotCallbackAnswerRequest(peer=entity, msg_id=msg_id, data=data))
    except Exception as exc:  # noqa: BLE001
        print("press error:", type(exc).__name__, str(exc)[:80], flush=True)
    await asyncio.sleep(3)
    return await client.get_messages(entity, ids=msg_id)


async def fresh_card(client, entity, series):
    """A new /start message, for when the list card disappears."""
    await client.send_message(entity, "/start " + series)
    await asyncio.sleep(5)
    for m in await client.get_messages(entity, limit=4):
        if buttons(m):
            return m
    return None


def is_gate(msg) -> bool:
    ts = texts(msg) if msg is not None else []
    return any(("تحقق" in t) or ("الإعلان" in t) for t in ts)


async def pass_gate(client, entity, card):
    """Wyay's ad gate: watch the ad (press once or twice), then verify."""
    for _round in range(4):
        if card is None:
            return card
        if not is_gate(card):
            return card
        ad = data_for(card, "مشاهدة الإعلان")
        if ad:
            print("gate: press ad", flush=True)
            card = await press(client, entity, card.id, ad)
            await asyncio.sleep(12)
            # the bot may ask for a second press of the ad button
            second = data_for(card, "مشاهدة الإعلان")
            if second:
                print("gate: press ad again", flush=True)
                card = await press(client, entity, card.id, second)
            await asyncio.sleep(25)
            for m in await client.get_messages(entity, limit=5):
                if buttons(m) and not is_gate(m):
                    return m
        verify = data_for(card, "تحقق")
        if verify:
            print("gate: press verify", flush=True)
            card = await press(client, entity, card.id, verify)
            await asyncio.sleep(5)
        for m in await client.get_messages(entity, limit=5):
            if buttons(m) and not is_gate(m):
                return m
    return card


async def wait_video(client, entity, marker: int):
    for _ in range(12):
        await asyncio.sleep(4)
        for m in await client.get_messages(entity, limit=6):
            if m.id <= marker:
                continue
            f = getattr(m, "file", None)
            if f and (f.mime_type or "").startswith("video"):
                return m
    return None


async def main() -> None:
    series = (os.environ.get("SERIES") or "").strip()
    first_ep = int((os.environ.get("FIRST_EP") or "").strip())
    last_ep = int((os.environ.get("LAST_EP") or first_ep).strip())
    quals = [q.strip() for q in (os.environ.get("QUALITIES") or "4xx,720,1080").split(",") if q.strip()]
    spacing = int(os.environ.get("SPACING") or "8")
    max_items = int(os.environ.get("MAX_ITEMS") or "24")
    fwd_gap = int(os.environ.get("FWD_GAP") or "10")
    client = TelegramClient(StringSession(render_get_env("TG_SESSION")), API_ID, API_HASH)
    await client.connect()
    collected = []
    entity = None
    bot = None
    try:
        me = await client.get_me()
        print("logged in as", me.username, me.id, "qualities", quals, flush=True)
        entity = await client.get_entity(WYAY)
        bot = await client.get_entity(OUR_BOT)
        card = await fresh_card(client, entity, series)
        if card is None:
            print("no card after /start", flush=True)
            return
        print("page starts with", texts(card)[:5], flush=True)
        card = await pass_gate(client, entity, card)
        print("after gate ->", texts(card)[:4] if card else None, flush=True)
        done = 0
        failed = []
        processed = 0
        stop = False
        for ep in range(first_ep, last_ep - 1, -1):
            if stop:
                break
            found = False
            for _attempt in range(10):
                if card is not None and is_gate(card):
                    card = await pass_gate(client, entity, card)
                    print("after gate ->", texts(card)[:4] if card else None, flush=True)
                    continue
                if card is not None and str(ep) in texts(card):
                    found = True
                    break
                nd = data_for(card, "التالي")
                if nd:
                    card = await press(client, entity, card.id, nd)
                    print("next page ->", texts(card)[:3], flush=True)
                    continue
                card = await fresh_card(client, entity, series)
                print("fresh card ->", texts(card)[:3] if card else None, flush=True)
                if card is None:
                    break
                if is_gate(card):
                    card = await pass_gate(client, entity, card)
            if not found:
                print("ep", ep, "not on any page", flush=True)
                failed.extend(f"{ep}:{q}" for q in quals)
                processed += len(quals)
                if processed >= max_items:
                    stop = True
                continue
            ep_data = data_for(card, str(ep))
            card_id = card.id
            page = await press(client, entity, card_id, ep_data)
            if not quality_label(page, "720")[1]:
                for m in await client.get_messages(entity, limit=3):
                    if quality_label(m, "720")[1]:
                        page = m
                        break
            for want in quals:
                if stop:
                    break
                ok = False
                for _ in range(2):
                    if page is None:
                        break
                    label, qd = quality_label(page, want)
                    if not qd:
                        break
                    marker = page.id
                    try:
                        await client(GetBotCallbackAnswerRequest(peer=entity, msg_id=page.id, data=qd))
                    except FloodWaitError as e:
                        w = int(getattr(e, "seconds", 60)) + 15
                        print("flood wait", w, flush=True)
                        await asyncio.sleep(w)
                        continue
                    except Exception as exc:  # noqa: BLE001
                        print("quality press error:", type(exc).__name__, str(exc)[:80], flush=True)
                    vid = await wait_video(client, entity, marker)
                    if vid is not None:
                        collected.append((ep, label, vid.id))
                        print("GOT ep", ep, label, "->", vid.id, flush=True)
                        ok = True
                        break
                    print("ep", ep, want, "no video", flush=True)
                if ok:
                    done += 1
                else:
                    failed.append(f"{ep}:{want}")
                processed += 1
                await asyncio.sleep(spacing)
                try:
                    page = await client.get_messages(entity, ids=page.id) if page is not None else None
                except Exception:  # noqa: BLE001
                    page = None
                if processed >= max_items:
                    stop = True
            bd = data_for(page, "الحلقات")
            if not bd:
                for m in await client.get_messages(entity, limit=4):
                    bd = data_for(m, "الحلقات")
                    if bd:
                        page = m
                        break
            card = await press(client, entity, page.id, bd) if bd else None
            print("back to list:", texts(card)[:4] if card else None, flush=True)
            await asyncio.sleep(4)
        print("PICKS done=", done, "failed=", failed, "collected=", len(collected), flush=True)
    finally:
        for ep, label, mid in collected:
            try:
                m = await client.get_messages(entity, ids=mid)
                await client.forward_messages(bot, [m], from_peer=entity)
                print("FWD ep", ep, label, "->", mid, flush=True)
            except FloodWaitError as e:
                w = int(getattr(e, "seconds", 60)) + 15
                print("fwd flood wait", w, flush=True)
                await asyncio.sleep(w)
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
        await client.disconnect()


asyncio.run(main())
