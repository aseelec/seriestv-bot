#!/usr/bin/env python3
"""Download an episode video (720/480) and upload it to the private catalog channel via the bot.

Runs inside GitHub Actions with:
  BOT_TOKEN, CHANNEL_ID, DATABASE_URL (secrets)
  EP_URL_720, EP_CAPTION_720, EP_URL_480, EP_CAPTION_480, SERIES_ID, EPISODE_NUMBER (env)

Uses a local Bot API server on 127.0.0.1:8081 (--local) so videos over 50 MB can be sent.
Extracts a clear frame (about 10% into the video) as a 320x180 JPEG thumbnail (<200 KB) and
sends it with the video so forwarded posts show a good preview instead of a blurry first frame.
Because Telegram does not deliver channel_post updates for a bot's own channel posts, the
script registers the episode row in the DB itself and sends the subscriber notification
(the same text/button the bot uses when it sees a new channel post).
"""
from __future__ import annotations

import asyncio
import html
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import requests

CHANNEL_ID = os.environ.get("CHANNEL_ID", "-1005912204319")
TOKEN = os.environ["BOT_TOKEN"]
API = f"https://api.telegram.org/bot{TOKEN}"
LOCAL_API = os.environ.get("LOCAL_BOT_API", "http://127.0.0.1:8081")
REFERER = "https://e.qamardrama.cc/"
UA = "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Mobile Safari/537.36"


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


def referer_for(url: str) -> str | None:
    low = url.lower()
    if "mp4plus" in low or "ok.ru" in low or "qamardrama" in low or "cdnz.quest" in low:
        return REFERER
    return None


def resolve_sources(url: str, max_height: int) -> str:
    """mp4plus embed pages hold a JW Player config with direct .mp4 links per quality."""
    if "mp4plus.org/embed" in url:
        try:
            page = requests.get(url, headers={"User-Agent": UA, "Referer": REFERER}, timeout=60).text
            pairs = re.findall(r'file:"(https?://[^"]+?\.mp4)",label:"(\d+)p"', page)
            cands = sorted(((int(q), u) for u, q in pairs), reverse=True)
            chosen = next((u for q, u in cands if q <= max_height), None) or (cands[0][1] if cands else None)
            if chosen:
                log(f"resolved mp4plus embed ({len(cands)} qualities {[q for q,_ in cands]}) -> {chosen}")
                return chosen
            log("mp4plus embed: no mp4 sources found")
        except Exception as exc:
            log("mp4plus embed resolve failed:", exc)
    return url


def curl_download(url: str, dest: Path, referer: str | None) -> bool:
    cmd = [
        "curl", "-L", "--fail", "--retry", "4", "--retry-delay", "3",
        "-A", UA, "--max-time", "1800", "-o", str(dest), url,
    ]
    if referer:
        cmd[cmd.index("-A"):cmd.index("-A")] = ["-e", referer]
    log("+", " ".join(cmd))
    r = subprocess.run(cmd)
    if r.returncode == 0 and dest.exists() and dest.stat().st_size > 1_000_000:
        return True
    log(f"curl failed rc={r.returncode} size={dest.stat().st_size if dest.exists() else 0}")
    return False


def ytdlp_download(url: str, dest: Path, max_height: int = 720, referer: str | None = None) -> bool:
    formats = [
        f"bv*[height<={max_height}][ext=mp4]+ba[ext=m4a]/b[height<={max_height}][ext=mp4]/"
        f"bv*[height<={max_height}]+ba/b[height<={max_height}]/b",
        f"best[height<={max_height}]/best",
    ]
    for fmt in formats:
        if dest.exists():
            dest.unlink()
        cmd = [
            "yt-dlp", "--no-playlist", "--retries", "10", "--fragment-retries", "20",
            "--socket-timeout", "30",
            "--user-agent", UA, "-f", fmt, "--merge-output-format", "mp4",
            "-o", str(dest), url,
        ]
        if referer:
            cmd[2:2] = ["--add-header", f"Referer:{referer}"]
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
    ref = referer_for(url)
    is_direct = ".mp4" in url.lower() and "ok.ru" not in url and "m3u8" not in url.lower()
    ok = False
    if is_direct:
        ok = curl_download(url, dest, ref)
        if not ok:
            ok = ytdlp_download(url, dest, max_height, ref)
    else:
        ok = ytdlp_download(url, dest, max_height, ref)
        if not ok:
            ok = curl_download(url, dest, ref)
    if not ok:
        raise SystemExit(f"download failed: {url}")
    log(f"downloaded {dest} ({dest.stat().st_size / 1e6:.1f} MB)")


def make_thumb(path: Path, dur: int) -> Path | None:
    """Extract a clear frame ~10% into the video as a 320x180 JPEG under 200 KB."""
    thumb = path.with_suffix(".thumb.jpg")
    ss = max(1, min(int((dur or 60) * 0.1), 300))
    for w, h, q in ((320, 180, "4"), (320, 180, "8"), (160, 90, "8")):
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-ss", str(ss), "-i", str(path), "-frames:v", "1",
            "-vf", f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black",
            "-q:v", q, str(thumb),
        ]
        subprocess.run(cmd)
        if thumb.exists() and 0 < thumb.stat().st_size <= 200_000:
            log(f"thumbnail {thumb.name} {w}x{h} {thumb.stat().st_size} bytes at {ss}s")
            return thumb
    if thumb.exists():
        log(f"thumbnail too large ({thumb.stat().st_size} bytes); sending without")
    else:
        log("thumbnail generation failed; sending without")
    return None


def upload(path: Path, caption: str) -> dict:
    w, h, dur = probe(path)
    log(f"uploading {path.name} {w}x{h} {dur}s caption={caption!r}")
    thumb = make_thumb(path, dur)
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
    if thumb:
        data["thumbnail"] = f"file://{thumb}"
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
            "has_thumb", bool((res.get("video") or {}).get("thumbnail")),
        )
        return {"ok": True, "message_id": res.get("message_id"), "file_id": (res.get("video") or {}).get("file_id")}
    log("sendVideo failed:", json.dumps(j)[:1000])
    log("retrying as multipart upload")
    with open(path, "rb") as f:
        files = {"video": (path.name, f, "video/mp4")}
        keep = ("chat_id", "caption", "supports_streaming", "width", "height", "duration")
        data2 = {k: v for k, v in data.items() if k in keep}
        if thumb:
            files["thumbnail"] = (thumb.name, open(thumb, "rb"), "image/jpeg")
        r2 = requests.post(url, data=data2, files=files, timeout=3600)
    log("sendVideo (multipart) status", r2.status_code)
    j2 = r2.json()
    if not j2.get("ok"):
        log("multipart failed:", json.dumps(j2)[:1000])
        raise SystemExit(f"sendVideo failed: {j2.get('description')}")
    res = j2["result"]
    log("message_id", res.get("message_id"), "file_id", (res.get("video") or {}).get("file_id"))
    return {"ok": True, "message_id": res.get("message_id"), "file_id": (res.get("video") or {}).get("file_id")}


def send_notifications(series_title: str, episode_number: int, episode_id: int, subs: list[int]) -> tuple[int, int]:
    text = f"🔔 حلقة جديدة من «{html.escape(series_title)}»: الحلقة {episode_number}"
    keyboard = {
        "inline_keyboard": [[{"text": f"▶️ الحلقة {episode_number}", "callback_data": f"ep:{episode_id}"}]]
    }
    sent = failed = 0
    for uid in subs:
        for attempt in range(3):
            try:
                r = requests.post(
                    f"{API}/sendMessage",
                    json={
                        "chat_id": int(uid),
                        "text": text,
                        "parse_mode": "HTML",
                        "reply_markup": keyboard,
                        "link_preview_options": {"is_disabled": True},
                    },
                    timeout=30,
                )
                j = r.json()
            except Exception as exc:
                log("notify error", uid, exc)
                j = {"ok": False}
            if j.get("ok"):
                sent += 1
                break
            if j.get("error_code") == 429:
                wait = float((j.get("parameters") or {}).get("retry_after", 1)) + 0.5
                time.sleep(min(wait, 60.0))
                continue
            failed += 1
            break
        time.sleep(0.05)
    return sent, failed


async def register_and_notify(series_id: int, episode_number: int, results: list[dict]) -> None:
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        log("no DATABASE_URL; skipping DB registration")
        return
    sys.path.insert(0, os.getcwd())
    from app.db import Database
    from app.utils import clean_caption

    db = Database(path=":memory:", url=url)
    await db.connect()
    series = await db.get_series(series_id)
    rows = await db.episodes_by_number(series_id, episode_number)
    existing = {r["quality"]: r for r in rows}
    existed_before = any(r.get("deleted_at") is None for r in rows)
    added = []
    for res in results:
        q = res["quality"]
        if q in existing:
            log(f"quality {q} already registered (message_id {existing[q]['source_message_id']})")
            continue
        ep = await db.add_episode(
            series_id=series_id,
            episode_number=episode_number,
            quality=q,
            title=clean_caption(res.get("caption", "")),
            source_chat_id=int(CHANNEL_ID),
            source_message_id=int(res["message_id"]),
            file_id=res.get("file_id"),
            media_type="video",
            ttl_days=7,
        )
        added.append(ep)
        log(f"registered quality {q} episode_id={ep['id']} message_id={ep['source_message_id']}")
    if added and not existed_before and series and series.get("is_active"):
        subs = await db.list_subscribers(series_id)
        sent, failed = send_notifications(series["title"], episode_number, int(added[0]["id"]), subs)
        log(f"subscriber notifications: sent={sent} failed={failed} total={len(subs)}")
    elif added and existed_before:
        log("episode already existed with another quality; skipping subscriber notification")
    rows = await db.episodes_by_number(series_id, episode_number)
    summary = [
        {
            "id": r["id"],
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

    asyncio.run(register_and_notify(series_id, episode_number, results))
    log("DONE", json.dumps(results, ensure_ascii=False))


if __name__ == "__main__":
    main()
