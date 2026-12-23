#!/usr/bin/env python3
"""Apply custom episode thumbnails automatically.

Telegram ignores sendVideo's `thumbnail` parameter when the video is passed as a file_id, so a
custom cover photo only shows when the video is re-uploaded together with it (new file_id).
This worker picks up every live episode row that has a custom thumbnail saved (thumbnail IS NOT
NULL), downloads its video through a local Bot API server (files > 20 MB work there), re-uploads
it to the private channel with a 320x180 JPEG cover (new file_id with the proper preview), and
updates the row: source_chat_id -> channel, source_message_id/file_id -> new, thumbnail -> NULL
(applied). Nothing else is needed from the admin after sending the photo to the bot.

Modes (env):
  VERIFY_ONLY=1  probe sendVideo(file_id + thumbnail) and report what preview Telegram attached
  ONCE=1         process pending rows once and exit
  LOOP_MINUTES=N poll the DB every 20s for N minutes (long-lived worker), then exit

Env: BOT_TOKEN, CHANNEL_ID, DATABASE_URL, SERIES_ID/EPISODE_NUMBER (optional filter),
     ADMIN_CHAT_ID (default 9219807388), LOCAL_BOT_API (default http://127.0.0.1:8081)
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import requests

TOKEN = os.environ["BOT_TOKEN"]
API = f"https://api.telegram.org/bot{TOKEN}"
FILE_API = f"https://api.telegram.org/file/bot{TOKEN}"
LOCAL_API = os.environ.get("LOCAL_BOT_API", "http://127.0.0.1:8081")
CHANNEL_ID = int(os.environ.get("CHANNEL_ID", "-1005912204319"))
ADMIN_CHAT_ID = int(os.environ.get("ADMIN_CHAT_ID", "9219807388"))
WORK = Path("/tmp/tgreupload")
TBA_HOST = "/tmp/tba"
TBA_CONT = "/var/lib/telegram-bot-api"
DSN = (os.environ.get("DATABASE_URL") or "").replace("channel_binding=require&", "").replace("&channel_binding=require", "")


def log(*a):
    print(*a, flush=True)


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()[:16]


def image_stats(data: bytes) -> dict:
    from PIL import Image

    im = Image.open(io.BytesIO(data)).convert("RGB")
    small = im.resize((16, 9))
    px = list(small.getdata())
    mean = tuple(round(sum(c[i] for c in px) / len(px), 1) for i in range(3))
    return {"size": im.size, "bytes": len(data), "mean": mean}


def image_diff(a: bytes, b: bytes) -> float:
    from PIL import Image

    ia = Image.open(io.BytesIO(a)).convert("RGB").resize((32, 18))
    ib = Image.open(io.BytesIO(b)).convert("RGB").resize((32, 18))
    pa = list(ia.getdata())
    pb = list(ib.getdata())
    tot = 0
    for x, y in zip(pa, pb):
        tot += abs(x[0] - y[0]) + abs(x[1] - y[1]) + abs(x[2] - y[2])
    return round(tot / (len(pa) * 3), 2)


def cloud_download_file_id(file_id: str) -> bytes:
    r = requests.get(f"{API}/getFile", params={"file_id": file_id}, timeout=120)
    j = r.json()
    if not j.get("ok"):
        raise RuntimeError(f"getFile failed: {j}")
    fp = j["result"]["file_path"]
    d = requests.get(f"{FILE_API}/{fp}", timeout=120)
    d.raise_for_status()
    return d.content


def make_thumb(src: bytes, dest: Path) -> Path:
    from PIL import Image

    im = Image.open(io.BytesIO(src)).convert("RGB")
    im.thumbnail((320, 320))
    if im.size != (320, 180):
        canvas = Image.new("RGB", (320, 180), (0, 0, 0))
        im2 = im.copy()
        im2.thumbnail((320, 180))
        canvas.paste(im2, ((320 - im2.width) // 2, (180 - im2.height) // 2))
        im = canvas
    for q in (85, 70, 55, 40):
        im.save(dest, "JPEG", quality=q, optimize=True)
        if dest.stat().st_size <= 200_000:
            break
    log(f"thumb {dest} {im.size} {dest.stat().st_size} bytes")
    return dest


def ffmpeg_probe(path: Path) -> tuple[int, int, int]:
    exe = None
    try:
        import imageio_ffmpeg  # type: ignore

        exe = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        exe = shutil.which("ffmpeg")
    if not exe:
        return 0, 0, 0
    p = subprocess.run([exe, "-hide_banner", "-i", str(path)], capture_output=True, text=True)
    err = p.stderr
    m = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", err)
    dur = int(float(m.group(1)) * 3600 + float(m.group(2)) * 60 + float(m.group(3))) if m else 0
    m2 = re.search(r", (\d{2,5})x(\d{2,5})", err)
    w, h = (int(m2.group(1)), int(m2.group(2))) if m2 else (0, 0)
    return w, h, dur


def local_get_file(file_id: str) -> str:
    """Resolve file_id on the local Bot API server and return a host path to the video."""
    r = requests.post(f"{LOCAL_API}/bot{TOKEN}/getFile", data={"file_id": file_id}, timeout=1200)
    j = r.json()
    if not j.get("ok"):
        raise RuntimeError(f"local getFile failed: {j}")
    fp = j["result"]["file_path"]
    log("local getFile:", fp, "size", j["result"].get("file_size"))
    host = TBA_HOST + fp[len(TBA_CONT):] if fp.startswith(TBA_CONT) else fp
    if os.path.exists(host):
        return host
    url = f"{LOCAL_API}/file/bot{TOKEN}/{fp.lstrip('/')}"
    log("downloading via", url)
    dest = WORK / ("dl_" + os.path.basename(fp))
    with requests.get(url, stream=True, timeout=3600) as resp:
        resp.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in resp.iter_content(1 << 20):
                if chunk:
                    f.write(chunk)
    return str(dest)


def local_send_video(video_host: str, thumb_host: str, caption: str, w: int, h: int, dur: int) -> dict:
    url = f"{LOCAL_API}/bot{TOKEN}/sendVideo"
    data = {
        "chat_id": str(CHANNEL_ID),
        "caption": caption,
        "supports_streaming": "true",
        "video": f"file://{video_host}",
        "thumbnail": f"file://{thumb_host}",
    }
    if w:
        data["width"] = str(w)
    if h:
        data["height"] = str(h)
    if dur:
        data["duration"] = str(dur)
    log("sendVideo(local):", json.dumps({k: v for k, v in data.items() if k not in ("video", "thumbnail")}, ensure_ascii=False))
    r = requests.post(url, data=data, timeout=3600)
    j = r.json()
    if not j.get("ok"):
        raise RuntimeError(f"local sendVideo failed: {j.get('description')}")
    return j["result"]


def inspect_preview(msg: dict, custom_thumb: bytes, label: str) -> str:
    video = msg.get("video") or {}
    thumb = video.get("thumbnail")
    log(f"[{label}] message_id={msg.get('message_id')} file_id={str(video.get('file_id'))[:40]} "
        f"thumbnail={'yes ' + str(thumb.get('width')) + 'x' + str(thumb.get('height')) if thumb else 'NONE'}")
    if not thumb:
        return "none"
    try:
        tbytes = cloud_download_file_id(thumb["file_id"])
        st = image_stats(tbytes)
        diff = image_diff(tbytes, custom_thumb)
        verdict = "MATCH" if diff < 20 else "DIFFER"
        log(f"[{label}] returned thumb: {st} sha={sha(tbytes)} diff_vs_custom={diff} -> {verdict}")
        return verdict.lower()
    except Exception as exc:  # noqa: BLE001
        log(f"[{label}] could not read returned thumbnail: {exc}")
        return "error"


def verify_file_id_behaviour(row: dict, thumb_host: Path, custom_thumb: bytes) -> None:
    """Probe: send the stored file_id with the custom thumbnail and see what preview sticks."""
    with open(thumb_host, "rb") as tf:
        r = requests.post(
            f"{API}/sendVideo",
            data={
                "chat_id": str(ADMIN_CHAT_ID),
                "video": row["file_id"],
                "caption": "اختبار الصورة المصغّرة (قبل إعادة الرفع)",
            },
            files={"thumbnail": (thumb_host.name, tf, "image/jpeg")},
            timeout=600,
        )
    j = r.json()
    log("verify sendVideo(file_id+thumbnail): http", r.status_code, "ok", j.get("ok"))
    if not j.get("ok"):
        log(json.dumps(j)[:400])
        return
    msg = j["result"]
    verdict = inspect_preview(msg, custom_thumb, "before:file_id+thumbnail")
    log("VERIFY RESULT file_id+thumbnail:", verdict)
    try:
        requests.post(f"{API}/deleteMessage", data={"chat_id": ADMIN_CHAT_ID, "message_id": msg["message_id"]}, timeout=60)
    except Exception:
        pass


async def _fetch(sql: str, *args):
    import asyncpg

    conn = await asyncpg.connect(DSN)
    try:
        return [dict(r) for r in await conn.fetch(sql, *args)]
    finally:
        await conn.close()


async def _execute(sql: str, *args):
    import asyncpg

    conn = await asyncpg.connect(DSN)
    try:
        return await conn.execute(sql, *args)
    finally:
        await conn.close()


def pending_rows(series_id: int | None = None, ep: int | None = None) -> list[dict]:
    from datetime import datetime, timezone

    now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    sql = (
        "SELECT id, series_id, episode_number, quality, source_chat_id, source_message_id, file_id, "
        "thumbnail, title FROM episodes WHERE thumbnail IS NOT NULL AND deleted_at IS NULL "
        "AND expires_at > $1"
    )
    args: list = [now_iso]
    if series_id is not None:
        args.append(series_id)
        sql += f" AND series_id = ${len(args)}"
    if ep is not None:
        args.append(ep)
        sql += f" AND episode_number = ${len(args)}"
    sql += " ORDER BY id"
    return asyncio.run(_fetch(sql, *args))


def apply_row(row: dict) -> bool:
    """Re-upload one episode row with its custom cover photo and update the DB row."""
    rid = int(row["id"])
    q = str(row["quality"])
    log(f"--- applying thumbnail: episode row {rid} (s{row['series_id']}e{row['episode_number']} {q}p) ---")
    if not row.get("file_id"):
        log("row has no file_id; skipping")
        return False
    src = cloud_download_file_id(str(row["thumbnail"]))
    log("custom thumbnail:", image_stats(src), "sha", sha(src))
    thumb_host = make_thumb(src, WORK / f"thumb_{rid}.jpg")
    custom_thumb = thumb_host.read_bytes()

    host = local_get_file(str(row["file_id"]))
    log("video downloaded:", host, round(os.path.getsize(host) / 1e6, 1), "MB")
    dest = WORK / f"ep_{row['series_id']}_{row['episode_number']}_{q}_{rid}.mp4"
    if os.path.abspath(host) != os.path.abspath(dest):
        try:
            os.link(host, dest)
        except OSError:
            shutil.copy(host, dest)
    w, h, dur = ffmpeg_probe(dest)
    log(f"probe {w}x{h} {dur}s")

    caption = f"#s{row['series_id']}e{row['episode_number']}" + (" 480p" if q == "480" else "")
    res = local_send_video(str(dest), str(thumb_host), caption, w, h, dur)
    video = res.get("video") or {}
    new_mid = int(res["message_id"])
    new_fid = video.get("file_id")
    log("new channel message:", new_mid, "file_id:", str(new_fid)[:40])
    verdict = inspect_preview(res, custom_thumb, f"after:upload {q}")

    asyncio.run(
        _execute(
            "UPDATE episodes SET source_chat_id=$1, source_message_id=$2, file_id=$3, thumbnail=NULL WHERE id=$4",
            CHANNEL_ID,
            new_mid,
            new_fid,
            rid,
        )
    )
    log("DB row updated:", rid, "-> source", CHANNEL_ID, new_mid)

    # delete the old channel post (only if it was in the channel; never touch the admin chat)
    old_chat = int(row.get("source_chat_id") or 0)
    old_mid = int(row.get("source_message_id") or 0)
    if old_chat == CHANNEL_ID and old_mid and old_mid != new_mid:
        try:
            d = requests.post(f"{API}/deleteMessage", data={"chat_id": CHANNEL_ID, "message_id": old_mid}, timeout=60).json()
            log("deleted old channel message", old_mid, "ok", d.get("ok"))
        except Exception as exc:  # noqa: BLE001
            log("could not delete old channel message:", exc)

    # sanity: the new file_id alone should now carry the custom preview
    r = requests.post(
        f"{API}/sendVideo",
        data={"chat_id": str(ADMIN_CHAT_ID), "video": str(new_fid), "caption": f"اختبار معاينة الحلقة {row['episode_number']} ({q}p)"},
        timeout=300,
    ).json()
    if r.get("ok"):
        inspect_preview(r["result"], custom_thumb, f"after:file_id-only {q}")
        try:
            requests.post(f"{API}/deleteMessage", data={"chat_id": ADMIN_CHAT_ID, "message_id": r["result"]["message_id"]}, timeout=60)
        except Exception:
            pass
    else:
        log("verify sendVideo(new file_id) failed:", json.dumps(r)[:300])

    for p in (dest, thumb_host):
        try:
            p.unlink()
        except OSError:
            pass
    if os.path.abspath(host) != os.path.abspath(dest):
        try:
            os.unlink(host)
        except OSError:
            pass
    # local Bot API server keeps copies of uploaded/downloaded videos on its disk
    try:
        for f in Path(TBA_HOST).rglob("*.mp4"):
            if f.stat().st_mtime < time.time() - 60:
                f.unlink()
    except Exception:
        pass
    try:
        st = os.statvfs("/tmp")
        log("free disk (GB):", round(st.f_bavail * st.f_frsize / 1e9, 1))
    except Exception:
        pass
    return verdict in ("match", "none")


def main() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    os.chmod(WORK, 0o777)
    series_id = os.environ.get("SERIES_ID") or ""
    ep = os.environ.get("EPISODE_NUMBER") or ""
    sid = int(series_id) if series_id.strip() else None
    epn = int(ep) if ep.strip() else None

    if os.environ.get("VERIFY_ONLY") == "1":
        rows = pending_rows(sid, epn)
        if not rows:
            log("VERIFY: no pending rows")
            return
        row = rows[0]
        src = cloud_download_file_id(str(row["thumbnail"]))
        log("stored thumbnail:", image_stats(src), "sha", sha(src), "(row", row["id"], "quality", row["quality"], ")")
        b64 = base64.b64encode(src).decode()
        for i in range(0, len(b64), 900):
            log("THUMB_B64 " + b64[i:i + 900])
        thumb_host = make_thumb(src, WORK / "verify_thumb.jpg")
        verify_file_id_behaviour(row, thumb_host, thumb_host.read_bytes())
        log("verify done")
        return

    loop_minutes = float(os.environ.get("LOOP_MINUTES") or 0)
    if loop_minutes <= 0:
        rows = pending_rows(sid, epn)
        log("pending rows:", [(r["id"], r["series_id"], r["episode_number"], r["quality"]) for r in rows])
        for row in rows:
            try:
                apply_row(row)
            except Exception as exc:  # noqa: BLE001
                log("FAILED row", row["id"], type(exc).__name__, str(exc)[:300])
        left = pending_rows(sid, epn)
        log("left pending:", [(r["id"], r["series_id"], r["episode_number"], r["quality"]) for r in left])
        log("DONE")
        return

    # long-lived worker: poll for pending thumbnails until the deadline
    deadline = time.time() + loop_minutes * 60
    fails: dict[int, float] = {}
    log(f"worker started for {loop_minutes} minutes")
    while time.time() < deadline:
        try:
            rows = pending_rows(sid, epn)
        except Exception as exc:  # noqa: BLE001
            log("db poll failed:", type(exc).__name__, str(exc)[:200])
            rows = []
        did_work = False
        for row in rows:
            rid = int(row["id"])
            if fails.get(rid, 0) > time.time():
                continue
            try:
                apply_row(row)
                fails.pop(rid, None)
                did_work = True
            except Exception as exc:  # noqa: BLE001
                fails[rid] = time.time() + 600
                log("FAILED row", rid, type(exc).__name__, str(exc)[:300])
        if not did_work and not rows:
            time.sleep(20)
        elif rows and not did_work:
            time.sleep(20)
    log("worker finished; left pending:", [(r["id"], r["quality"]) for r in pending_rows(sid, epn)])
    log("DONE")


if __name__ == "__main__":
    main()
