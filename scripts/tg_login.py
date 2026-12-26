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
BASE = "https://api.render.com/v1"


def render_get_env(key: str) -> str:
    req = urllib.request.Request(
        f"{BASE}/services/{SVC}/env-vars/{key}",
        headers={
            "Authorization": "Bearer " + RENDER_KEY,
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.load(resp)
            if isinstance(data, dict):
                return str(data.get("value") or "")
    except urllib.error.HTTPError as e:
        print("render get env", key, e.code)
    return ""


def render_put_env(key: str, value: str) -> bool:
    body = json.dumps({"value": value}).encode()
    req = urllib.request.Request(
        f"{BASE}/services/{SVC}/env-vars/{key}",
        data=body,
        method="PUT",
        headers={
            "Authorization": "Bearer " + RENDER_KEY,
            "Accept": "application/json",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            print("render env save", key, "status:", resp.status)
            return True
    except urllib.error.HTTPError as e:
        print("render put env failed", key, e.code, e.read()[:200])
        return False


async def main() -> None:
    existing = ""
    if ACTION == "verify":
        existing = render_get_env("TG_TMP_SESSION")
        if not existing:
            print("no tmp session found")
            return
    client = TelegramClient(StringSession(existing), API_ID, API_HASH)
    await client.connect()
    try:
        if ACTION == "send":
            sent = await client.send_code_request(PHONE)
            print("PHONE_CODE_HASH=" + sent.phone_code_hash)
            render_put_env("TG_TMP_SESSION", client.session.save())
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
            render_put_env("TG_SESSION", session)
            print("SESSION_SAVED")
        else:
            print("unknown action")
    finally:
        await client.disconnect()


asyncio.run(main())
