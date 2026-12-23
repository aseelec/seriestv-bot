#!/usr/bin/env python3
import asyncio
import json
import os
import shutil
import subprocess
from pathlib import Path

import asyncpg
import requests

TOKEN = os.environ["BOT_TOKEN"]
LOCAL = os.environ.get("LOCAL_BOT_API", "http://127.0.0.1:8081")
SERIES_ID = int(os.environ.get("SERIES_ID", "2"))
EPISODE_NUMBER = int(os.environ.get("EPISODE_NUMBER", "59"))
QUALITY = int(os.environ.get("QUALITY", "720"))
OUT = Path(os.environ.get("OUT_PATH", "/tmp/tg_ep/channel_720.mp4"))
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"


async def find_file_id():
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    try:
        rows = await conn.fetch(
            "SELECT * FROM episodes WHERE series_id=$1 AND episode_number=$2",
            SERIES_ID,
            EPISODE_NUMBER,
        )
    finally:
        await conn.close()
    for r in rows:
        d = dict(r)
        print({k: (str(v)[:40] if k == "file_id" else v) for k, v in d.items()})
    for r in rows:
        d = dict(r)
        if str(d.get("quality", QUALITY)) == str(QUALITY) and d.get("file_id"):
            return d["file_id"], d.get("source_message_id")
    for r in rows:
        d = dict(r)
        if d.get("file_id"):
            return d["file_id"], d.get("source_message_id")
    raise SystemExit("no file_id found")


def upload_temp_sh() -> str | None:
    print("uploading to temp.sh ...")
    r = subprocess.run(
        ["curl", "-s", "-A", UA, "--max-time", "1800", "-F", f"file=@{OUT}", "https://temp.sh/upload"],
        capture_output=True, text=True,
    )
    out = (r.stdout or "").strip()
    print("temp.sh:", out[:400], r.stderr[-200:])
    for tok in out.split():
        if tok.startswith("https://"):
            return tok
    return None


def upload_0x0() -> str | None:
    print("uploading to 0x0.st ...")
    r = subprocess.run(
        ["curl", "-s", "-A", UA, "--max-time", "1800", "-F", f"file=@{OUT}", "https://0x0.st"],
        capture_output=True, text=True,
    )
    out = (r.stdout or "").strip()
    print("0x0.st:", out[:400], r.stderr[-200:])
    if out.startswith("http"):
        return out.splitlines()[0].strip()
    return None


def upload_fileio() -> str | None:
    print("uploading to file.io ...")
    r = subprocess.run(
        ["curl", "-s", "-A", UA, "--max-time", "1800", "-F", f"file=@{OUT}", "https://file.io"],
        capture_output=True, text=True,
    )
    out = (r.stdout or "").strip()
    print("file.io:", out[:600])
    try:
        j = json.loads(out)
        return j.get("link")
    except Exception:
        return None


def upload_litterbox_curl() -> str | None:
    print("uploading to litterbox (curl)...")
    r = subprocess.run(
        [
            "curl", "-s", "-A", UA, "--max-time", "1800",
            "-F", "reqtype=fileupload", "-F", "time=72h",
            "-F", f"fileToUpload=@{OUT}",
            "https://litterbox.catbox.moe/resources/internals/api.php",
        ],
        capture_output=True, text=True,
    )
    out = (r.stdout or "").strip()
    print("litterbox:", out[:300])
    if out.startswith("http"):
        return out
    return None


def main():
    file_id, source_msg = asyncio.run(find_file_id())
    print("file_id prefix:", file_id[:40], "source_message_id:", source_msg)
    r = requests.get(f"{LOCAL}/bot{TOKEN}/getFile", params={"file_id": file_id}, timeout=900)
    print("getFile", r.status_code, r.text[:400])
    j = r.json()
    if not j.get("ok"):
        raise SystemExit("getFile failed")
    fp = j["result"]["file_path"]
    if not fp.startswith("/"):
        fp = "/var/lib/telegram-bot-api/" + fp
    OUT.parent.mkdir(parents=True, exist_ok=True)
    if Path(fp).exists():
        shutil.copyfile(fp, OUT)
    else:
        subprocess.run(["docker", "cp", "tba:" + fp, str(OUT)], check=True)
    print("copied", OUT, OUT.stat().st_size)
    pr = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=codec_type,width,height,r_frame_rate:format=duration", "-of", "json", str(OUT)],
        capture_output=True, text=True,
    )
    print("probe:", pr.stdout[:800])
    url = None
    for fn in (upload_temp_sh, upload_0x0, upload_fileio, upload_litterbox_curl):
        try:
            url = fn()
        except Exception as e:
            print("upload error", fn.__name__, e)
        if url:
            break
    print("DOWNLOAD_URL=", url)
    if not url:
        raise SystemExit("no upload host worked")


if __name__ == "__main__":
    main()
