#!/usr/bin/env python3
"""Download an episode video (720/480) and upload it to the private catalog channel via the bot.

Runs inside GitHub Actions with:
  BOT_TOKEN, CHANNEL_ID, DATABASE_URL (secrets)
  EP_URL_720, EP_CAPTION_720, EP_URL_480, EP_CAPTION_480, SERIES_ID, EPISODE_NUMBER (env)

Uses a local Bot API server on 127.0.0.1:8081 (--local) so videos over 50 MB can be sent.
The channel post is picked up by the running bot (channel_post -> episodes table, subscriber
notifications). If the bot did not record the row within 90s, the script inserts it directly.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import requests

CHANNEL_ID = os.environ.get("CHANNEL_ID", "-1005912204319")
TOKEN = os.environ["BOT_TOKEN"]
LOCAL_API = os.environ.get("LOCAL_BOT_API", "http://127.0.0.1:8081")
REFERER = "https://e.qamardrama.cc/"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"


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


def resolve_sources(url: str, max_height: int) -> str:
    """mp4plus embed pages hold a JW Player config with direct .mp4 links per quality."""
    if "mp4plus.org/embed" in url:
        try:
            html = requests.get(url, headers={"User-Agent": UA, "Referer": REFERER}, timeout=60).text
            pairs = re.findall(r'file:"(https?://[^"]+?\.mp4)",label:"(\d+)p"', html)
            cands = sorted(((int(q), u) for u, q in pairs), reverse=True)
            chosen = next((u for q, u in cands if q <= max_height), None) or (cands[0][1] if cands else None)
            if chosen:
                log(f"resolved mp4plus embed ({len(cands)} qualities {[q for q,_ in cands]}) -> {chosen}")
                return chosen
            log("mp4plus embed: no mp4 sources found")
        except Exception as exc:
            log("mp4plus embed resolve failed:", exc)
    return url


def curl_download(url: str, dest: Path) -> bool:
    cmd = [
        "curl", "-L", "--fail", "--retry", "4", "--retry-delay", "3",
        "-A", UA, "-e", REFERER, "--max-time", "1800", "-o", str(dest), url,
    ]
    log("+", " ".join(cmd))
    r = subprocess.run(cmd)
    if r.returncode == 0 and dest.exists() and dest.stat().st_size > 1_000_000:
        return True
    log(f"curl failed rc={r.returncode} size={dest.stat().st_size if dest.exists() else 0}")
    return False


def ytdlp_download(url: str, dest: Path, max_height: int = 720) -> bool:
    if dest.exists():
        dest.unlink()
    fmt = (
        f"bv*[height<={max_height}][ext=mp4]+ba[ext=m4a]/"
        f"b[height<={max_height}][ext=mp4]/"
        f"bv*[height<={max_height}]+ba/b[height<={max_height}]/b"
    )
    cmd = [
        "yt-dlp", "--no-playlist", "--retries", "10", "--fragment-retries", "20",
        "--socket-timeout", "30", "--add-header", f"Referer:{REFERER}",
        "--user-agent", UA, "-f", fmt, "--merge-output-format", "mp4",
        "-o", str(dest), url,
    ]
    log("+", " ".join(cmd))
    r = subprocess.run(cmd)
    if r.returncode == 0 and dest.exists() and dest.stat().st_size > 1_000_000:
        return True
    log(f"yt-dlp failed rc={r.returncode} size={dest.stat().st_size if dest.exists() else 0}")
    return False


def download(url: str, dest: Path, max_height: int) -> None:
    if not url:
        return
    url = resolve_sources(url, max_height)
    is_direct = ".mp4" in url.lower() and "ok.ru" not in url
    ok = False
    if is_direct:
        ok = curl_download(url, dest)
        if not ok:
            ok = ytdlp_download(url, dest, max_height)
    else:
        ok = ytdlp_download(url, dest, max_height)
        if not ok:
            ok = curl_download(url, dest)
    if not ok:
        raise SystemExit(f"download failed: {url}")
    log(f"downloaded {dest} ({dest.stat().st_size / 1e6:.1f} MB)")


def upload(path: Path, caption: str) -> dict:
    w, h, dur = probe(path)
    log(f"uploading {path.name} {w}x{h} {dur}s caption={caption!r}")
    url = f"{LOCAL_API}/bot{TOKEN}/sendVideo"
    data = {
        "chat_id": CHANNEL_ID,
        "caption": caption,
        "supports_streaming": "true",
        "width": str(w),
        "height": str(h),
        "duration": str(dur),
        "video": f"file://{path}",
    }
    r = requests.post(url, data=data, timeout=3600)
    log("sendVideo status", r.status_code)
    try:
        j = r.json()
    except Exception:
        log(r.text[:1000])
        raise
    if j.get("ok"):
        res = j["result"]
        log(
            "message_id", res.get("message_id"),
            "video size", (res.get("video") or {}).get("file_size"),
            "file_id", (res.get("video") or {}).get("file_id"),
        )
        return {"ok": True, "message_id": res.get("message_id"), "file_id": (res.get("video") or {}).get("file_id")}
    log("sendVideo failed:", json.dumps(j)[:1000])
    log("retrying as multipart upload")
    with open(path, "rb") as f:
        files = {"video": (path.name, f, "video/mp4")}
        data2 = {k: v for k, v in data.items() if k != "video"}
        r2 = requests.post(url, data=data2, files=files, timeout=3600)
    log("sendVideo (multipart) status", r2.status_code)
    j2 = r2.json()
    if not j2.get("ok"):
        log("multipart failed:", json.dumps(j2)[:1000])
        raise SystemExit(f"sendVideo failed: {j2.get('description')}")
    res = j2["result"]
    log("message_id", res.get("message_id"), "file_id", (res.get("video") or {}).get("file_id"))
    return {"ok": True, "message_id": res.get("message_id"), "file_id": (res.get("video") or {}).get("file_id")}


async def verify_db(series_id: int, episode_number: int, results: list[dict]) -> None:
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        log("no DATABASE_URL; skipping DB verification")
        return
    sys.path.insert(0, os.getcwd())
    from app.db import Database

    db = Database(path=":memory:", url=url)
    await db.connect()
    rows = await db.episodes_by_number(series_id, episode_number)
    by_quality = {r["quality"]: r for r in rows}
    waited = 0
    while waited < 90 and len(by_quality) < len(results):
        await asyncio.sleep(5)
        waited += 5
        rows = await db.episodes_by_number(series_id, episode_number)
        by_quality = {r["quality"]: r for r in rows}
        log(f"waiting for bot to register rows... {sorted(by_quality)}")

    for res in results:
        q = res["quality"]
        if q in by_quality:
            continue
        log(f"row missing for quality {q}; inserting directly")
        await db.add_episode(
            series_id=series_id,
            episode_number=episode_number,
            title="",
            source_chat_id=int(CHANNEL_ID),
            source_message_id=int(res["message_id"]),
            file_id=res["file_id"],
            media_type="video",
            ttl_days=7,
            quality=q,
        )
    rows = await db.episodes_by_number(series_id, episode_number)
    summary = [
        {
            "quality": r["quality"],
            "series_id": r["series_id"],
            "episode_number": r["episode_number"],
            "source_message_id": r["source_message_id"],
            "file_id": (r.get("file_id") or "")[:40],
            "added_at": r["added_at"],
            "expires_at": r["expires_at"],
        }
        for r in rows
    ]
    log("DB rows:", json.dumps(summary, ensure_ascii=False))
    await db.close()


def main() -> None:
    series_id = int(os.environ["SERIES_ID"])
    episode_number = int(os.environ["EPISODE_NUMBER"])
    tmp = Path(os.environ.get("EP_DIR") or "/tmp/tg_ep")
    tmp.mkdir(parents=True, exist_ok=True)
    log("episode dir:", tmp, oct(tmp.stat().st_mode & 0o777))

    jobs = []
    if os.environ.get("EP_URL_720"):
        jobs.append(("720", os.environ["EP_URL_720"], os.environ.get("EP_CAPTION_720", "")))
    if os.environ.get("EP_URL_480"):
        jobs.append(("480", os.environ["EP_URL_480"], os.environ.get("EP_CAPTION_480", "")))
    if not jobs:
        raise SystemExit("no video URLs given")

    results = []
    for quality, url, caption in jobs:
        dest = tmp / f"ep_{series_id}_{episode_number}_{quality}.mp4"
        download(url, dest, int(quality))
        res = upload(dest, caption)
        res["quality"] = quality
        res["caption"] = caption
        results.append(res)

    asyncio.run(verify_db(series_id, episode_number, results))
    log("DONE", json.dumps(results, ensure_ascii=False))


if __name__ == "__main__":
    main()
