import asyncio
import json
import os
import urllib.error
import urllib.request

from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError
from telethon.sessions import StringSession

API_ID = int(os.environ["TG_API_ID"].strip())
API_HASH = os.environ["TG_API_HASH"].strip()
PHONE = "+" + os.environ["PHONE"].strip()
ACTION = (os.environ.get("ACTION") or "").strip().lower()
CODE = (os.environ.get("CODE") or "").strip()
HASH = (os.environ.get("HASH") or "").strip()
RENDER_KEY = os.environ.get("RENDER_API_KEY", "").strip()
SVC = "srv-dclfh4e1egvs73bnnk2g"


def save_session_render(value: str) -> None:
    body = json.dumps({"value": value}).encode()
    req = urllib.request.Request(
        f"https://api.render.com/v1/services/{SVC}/env-vars/TG_SESSION",
        data=body,
        method="PUT",
        headers={
            "Authorization": "Bearer " + RENDER_KEY,
            "Accept": "application/json",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        print("render env save status:", resp.status)


async def main() -> None:
    client = TelegramClient(StringSession(""), API_ID, API_HASH)
    await client.connect()
    try:
        if ACTION == "send":
            sent = await client.send_code_request(PHONE)
            print("PHONE_CODE_HASH=" + sent.phone_code_hash)
        elif ACTION == "verify":
            if not CODE or not HASH:
                print("missing code or hash")
                return
            try:
                await client.sign_in(PHONE, CODE, phone_code_hash=HASH)
            except SessionPasswordNeededError:
                print("NEED_PASSWORD")
                return
            session = client.session.save()
            save_session_render(session)
            print("SESSION_SAVED")
        else:
            print("unknown action")
    finally:
        await client.disconnect()


asyncio.run(main())
