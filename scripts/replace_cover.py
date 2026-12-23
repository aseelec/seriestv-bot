#!/usr/bin/env python3
"""Re-upload an episode's stored videos with a custom cover (thumbnail).

Telegram ignores the `thumbnail` parameter when a video is sent by file_id, so a new
preview only sticks when the video file itself is uploaded again together with the
thumbnail. This script reads the episode's current file_ids from the DB, downloads the
videos through the local Bot API server, re-sends each quality to the catalog channel
with the cover JPEG attached as thumbnail and the `#sXeY` / `#sXeY 480p` caption, then
updates the episode rows (source_chat_id, source_message_id, file_id) so the bot's
copy_message delivers the new post with the new preview.

Env (secrets): BOT_TOKEN, CHANNEL_ID, DATABASE_URL
Env (inputs):  SERIES_ID, EPISODE_NUMBER, COVER_PATH, QUALITIES (optional, comma list)
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import requests

CHANNEL_ID = os.environ.get("CHANNEL_ID", "-1005912204319")
TOKEN = os.environ["BOT_TOKEN"]
LOCAL_API = os.environ.get("LOCAL_BOT_API", "http://127.0.0.1:8081")
SERIES_ID = int(os.environ["SERIES_ID"])
EPISODE_NUMBER = int(os.environ["EPISODE_NUMBER"])
COVER = Path(os.environ.get("COVER_PATH") or "covers/s3e12_cover.jpg")
ONLY = [q.strip() for q in os.environ.get("QUALITIES", "").split(",") if q.strip()]
TMP = Path(os.environ.get("EP_DIR") or "/tmp/tg_ep")


def log(*a):
    print(*a, flush=True)


def probe(path: Path) -> tuple[int, int, int]:
    try:
        out = subprocess.check_output(
            [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=width,height:format=duration", "-of", "json", str(path),
            ],
            stderr=subprocess.DEVNULL,
        )
        j = json.loads(out)
        st = j["streams"][0]
        return int(st["width"]), int(st["height"]), int(round(float(j["format"]["duration"])))
    except Exception as exc:
        log("ffprobe unavailable/failed:", exc)
    p = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(path)], capture_output=True, text=True)
    err = p.stderr
    m = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", err)
    dur = int(float(m.group(1)) * 3600 + float(m.group(2)) * 60 + float(m.group(3))) if m else 0
    m2 = re.search(r", (\d{2,5})x(\d{2,5})", err)
    if not m2:
        raise SystemExit(f"cannot probe video: {err[-500:]}")
    return int(m2.group(1)), int(m2.group(2)), dur


def _dsn() -> str:
    url = os.environ["DATABASE_URL"].strip()
    return url.replace("channel_binding=require&", "").replace("&channel_binding=require", "")


async def load_rows() -> list[dict]:
    import asyncpg

    conn = await asyncpg.connect(_dsn())
    try:
        rows = await conn.fetch(
            "SELECT id, quality, file_id, source_chat_id, source_message_id "
            "FROM episodes WHERE series_id=$1 AND episode_number=$2 AND deleted_at IS NULL "
            "ORDER BY quality DESC",
            SERIES_ID,
            EPISODE_NUMBER,
        )
    finally:
        await conn.close()
    return [dict(r) for r in rows]


async def save_row(row_id: int, chat_id: int, message_id: int, file_id: str | None) -> None:
    import asyncpg

    conn = await asyncpg.connect(_dsn())
    try:
        await conn.execute(
            "UPDATE episodes SET source_chat_id=$1, source_message_id=$2, file_id=$3 "
            "WHERE id=$4",
            chat_id,
            message_id,
            file_id,
            row_id,
        )
    finally:
        await conn.close()


async def print_rows() -> None:
    import asyncpg

    conn = await asyncpg.connect(_dsn())
    try:
        rows = await conn.fetch(
            "SELECT id, quality, source_chat_id, source_message_id, "
            "left(file_id, 48) AS file_id, added_at, expires_at, deleted_at "
            "FROM episodes WHERE series_id=$1 AND episode_number=$2 ORDER BY quality DESC",
            SERIES_ID,
            EPISODE_NUMBER,
        )
    finally:
        await conn.close()
    log("DB rows now:", json.dumps([dict(r) for r in rows], ensure_ascii=False, default=str))


def fetch_file(file_id: str, dest: Path, timeout: int = 3600, min_bytes: int = 1000) -> None:
    """Download a file from Telegram through the local Bot API server."""
    r = requests.get(
        f"{LOCAL_API}/bot{TOKEN}/getFile", params={"file_id": file_id}, timeout=timeout
    )
    j = r.json()
    if not j.get("ok"):
        raise RuntimeError(f"getFile failed: {json.dumps(j)[:400]}")
    fp = j["result"]["file_path"]
    inside = fp if fp.startswith("/") else "/var/lib/telegram-bot-api/" + fp
    if Path(inside).exists():
        shutil.copyfile(inside, dest)
    else:
        subprocess.run(["docker", "cp", f"tba:{inside}", str(dest)], check=True)
    if not dest.exists() or dest.stat().st_size < min_bytes:
        raise RuntimeError(f"downloaded file missing or too small: {dest}")


def upload_with_cover(path: Path, cover: Path, caption: str) -> dict:
    w, h, dur = probe(path)
    log(
        f"uploading {path.name} {w}x{h} {dur}s caption={caption!r} "
        f"cover={cover.name} ({cover.stat().st_size} bytes)"
    )
    url = f"{LOCAL_API}/bot{TOKEN}/sendVideo"
    data = {
        "chat_id": CHANNEL_ID,
        "caption": caption,
        "supports_streaming": "true",
        "width": str(w),
        "height": str(h),
        "duration": str(dur),
        "video": f"file://{path}",
        "thumbnail": f"file://{cover}",
    }
    r = requests.post(url, data=data, timeout=3600)
    log("sendVideo status", r.status_code)
    try:
        j = r.json()
    except Exception:
        log(r.text[:1000])
        raise
    if not j.get("ok"):
        log("sendVideo failed:", json.dumps(j)[:1000])
        log("retrying as multipart upload")
        with open(path, "rb") as vf, open(cover, "rb") as cf:
            files = {
                "video": (path.name, vf, "video/mp4"),
                "thumbnail": (cover.name, cf, "image/jpeg"),
            }
            keep = ("chat_id", "caption", "supports_streaming", "width", "height", "duration")
            data2 = {k: v for k, v in data.items() if k in keep}
            r2 = requests.post(url, data=data2, files=files, timeout=3600)
        log("sendVideo (multipart) status", r2.status_code)
        j = r2.json()
        if not j.get("ok"):
            log("multipart failed:", json.dumps(j)[:1000])
            raise RuntimeError(f"sendVideo failed: {j.get('description')}")
    res = j["result"]
    video = res.get("video") or {}
    thumb = video.get("thumbnail") or {}
    log(
        "message_id", res.get("message_id"),
        "file_id", (video.get("file_id") or "")[:48],
        "video size", video.get("file_size"),
        "thumb", {k: thumb.get(k) for k in ("width", "height", "file_size", "file_id")},
    )
    return {
        "message_id": res.get("message_id"),
        "file_id": video.get("file_id"),
        "thumbnail": thumb,
    }


def cover_similarity(thumb_fid: str, cover: Path) -> float | None:
    """Download the stored thumbnail and compare it with the cover image."""
    try:
        from PIL import Image

        dst = TMP / "returned_thumb.jpg"
        if dst.exists():
            dst.unlink()
        fetch_file(thumb_fid, dst, timeout=600, min_bytes=200)
        a = Image.open(dst).convert("RGB").resize((32, 18))
        b = Image.open(cover).convert("RGB").resize((32, 18))
        pa, pb = list(a.getdata()), list(b.getdata())
        diff = sum(
            abs(x[0] - y[0]) + abs(x[1] - y[1]) + abs(x[2] - y[2])
            for x, y in zip(pa, pb)
        ) / (len(pa) * 3 * 255)
        sim = 1.0 - diff
        log(f"thumbnail-vs-cover similarity: {sim:.3f}")
        return sim
    except Exception as exc:  # noqa: BLE001
        log("thumbnail comparison skipped:", exc)
        return None


def main() -> None:
    TMP.mkdir(parents=True, exist_ok=True)
    if not COVER.exists():
        raise SystemExit(f"cover not found: {COVER}")
    local_cover = TMP / "cover.jpg"
    shutil.copyfile(COVER, local_cover)
    os.chmod(local_cover, 0o644)
    log("cover:", COVER, COVER.stat().st_size, "bytes")

    rows = asyncio.run(load_rows())
    log("episode rows:", [(r["id"], r["quality"], bool(r.get("file_id"))) for r in rows])
    if not rows:
        raise SystemExit("no active episode rows found")

    results = []
    failed = []
    for row in rows:
        q = str(row["quality"])
        if ONLY and q not in ONLY:
            continue
        if not row.get("file_id"):
            log(f"quality {q}: no file_id; skipping")
            failed.append(q)
            continue
        dest = TMP / f"ep_{SERIES_ID}_{EPISODE_NUMBER}_{q}.mp4"
        try:
            fetch_file(row["file_id"], dest)
            log(f"quality {q}: fetched {dest.stat().st_size / 1e6:.1f} MB")
            caption = f"#s{SERIES_ID}e{EPISODE_NUMBER}"
            if q not in ("1080", "720"):
                caption += f" {q}p"
            res = upload_with_cover(dest, local_cover, caption)
            thumb = res.get("thumbnail") or {}
            if thumb.get("file_id"):
                cover_similarity(thumb["file_id"], COVER)
            asyncio.run(
                save_row(int(row["id"]), int(CHANNEL_ID), int(res["message_id"]), res.get("file_id"))
            )
            results.append(
                {
                    "quality": q,
                    "row_id": row["id"],
                    "message_id": res.get("message_id"),
                    "file_id": (res.get("file_id") or "")[:40],
                }
            )
            log(f"quality {q}: DB row updated -> message_id {res.get('message_id')}")
        except Exception as exc:  # noqa: BLE001
            log(f"quality {q} FAILED: {exc}")
            failed.append(q)
        finally:
            try:
                if dest.exists():
                    dest.unlink()
            except OSError:
                pass

    asyncio.run(print_rows())
    log("DONE", json.dumps(results, ensure_ascii=False))
    if failed:
        log("FAILED qualities:", failed)
        sys.exit(1)


if __name__ == "__main__":
    main()
