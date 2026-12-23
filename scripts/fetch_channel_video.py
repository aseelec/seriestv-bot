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
    raise SystemExit("no file_id found for quality %s" % QUALITY)


def main():
    file_id, source_msg = asyncio.run(find_file_id())
    print("file_id prefix:", file_id[:40], "source_message_id:", source_msg)
    r = requests.get(
        f"{LOCAL}/bot{TOKEN}/getFile",
        params={"file_id": file_id},
        timeout=900,
    )
    print("getFile", r.status_code, r.text[:600])
    j = r.json()
    if not j.get("ok"):
        raise SystemExit("getFile failed")
    fp = j["result"]["file_path"]
    p = Path(fp)
    if not p.exists():
        for base in ("/var/lib/telegram-bot-api", "/tmp/tg_ep", "/tmp"):
            cand = Path(base) / fp.lstrip("/")
            if cand.exists():
                p = cand
                break
    print("source path", p, "exists", p.exists())
    if not p.exists():
        raise SystemExit("file not on disk: " + fp)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(p, OUT)
    print("copied", OUT, OUT.stat().st_size)
    pr = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "stream=codec_type,width,height,r_frame_rate:format=duration",
            "-of", "json", str(OUT),
        ],
        capture_output=True, text=True,
    )
    print("probe:", pr.stdout[:1200], pr.stderr[:300])
    url = None
    try:
        print("uploading to litterbox...")
        with open(OUT, "rb") as f:
            resp = requests.post(
                "https://litterbox.catbox.moe/resources/internals/api.php",
                data={"reqtype": "fileupload", "time": "72h"},
                files={"fileToUpload": ("hob59_720.mp4", f)},
                timeout=3600,
            )
        print("litterbox", resp.status_code, resp.text[:300])
        if resp.status_code == 200 and resp.text.strip().startswith("http"):
            url = resp.text.strip()
    except Exception as e:
        print("litterbox error", e)
    if not url:
        try:
            print("uploading to bashupload...")
            resp = subprocess.run(
                ["curl", "-s", "-T", str(OUT), "https://bashupload.com/hob59_720.mp4"],
                capture_output=True, text=True, timeout=3600,
            )
            print(resp.stdout[-600:], resp.stderr[-300:])
            for line in resp.stdout.split():
                if line.startswith("https://") and "bashupload" in line:
                    url = line
                    break
        except Exception as e:
            print("bashupload error", e)
    print("DOWNLOAD_URL=", url)
    if not url:
        raise SystemExit("no upload host worked")


if __name__ == "__main__":
    main()
