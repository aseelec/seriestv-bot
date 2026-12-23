#!/usr/bin/env python3
"""Cut 10 x 55.000s clips of Hab Aswad ep59 from the 720p master (GitHub Actions).

1) Download the 720p master from temp.sh (POST) with a Telegram channel fallback.
2) Fetch the 480p reference from the catalog channel (local Bot API) and align
   every candidate window from the 480 timeline onto the 720 timeline by audio
   cross-correlation (the two files differ by ~1.9 s).
3) Cut 55.000 s at each aligned 720 start (libx264 crf18, audio stream copied).
4) Verify duration/frames/resolution/decode and audio levels against the source.
5) Upload to litterbox/0x0.st and write report.json (also kept as artifact).
"""
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import time
import wave
from pathlib import Path

import numpy as np
from scipy.signal import fftconvolve

LABEL = os.environ.get("LABEL", "clips59")
OUT = Path("out") / LABEL
OUT.mkdir(parents=True, exist_ok=True)

URL_720 = os.environ.get("URL_720", "https://temp.sh/mONnO/channel_720.mp4")
TOKEN = os.environ.get("BOT_TOKEN", "")
DB_URL = os.environ.get("DATABASE_URL", "")
SERIES_ID = int(os.environ.get("SERIES_ID", "2"))
EPISODE = int(os.environ.get("EPISODE", "59"))
LOCAL = os.environ.get("LOCAL_BOT_API", "http://127.0.0.1:8081")
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
SR = 16000

CANDIDATES_480 = [
    207.20, 381.78, 598.40, 902.17, 1100.47,
    1263.96, 1395.12, 2025.51, 2252.60, 2371.30,
]


def log(*a):
    print(*a, flush=True)


def probe_video(path):
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height,r_frame_rate,avg_frame_rate,nb_frames,codec_name",
        "-show_entries", "format=duration", "-of", "json", str(path),
    ])
    j = json.loads(out)
    st = j["streams"][0]
    return {
        "width": int(st["width"]), "height": int(st["height"]),
        "fps": st.get("r_frame_rate"), "nb_frames_declared": st.get("nb_frames"),
        "duration": float(j["format"]["duration"]),
    }


def download_temp_720(url, dest):
    for attempt in (1, 2):
        log(f"temp.sh download attempt {attempt}: {url}")
        try:
            subprocess.run(
                ["curl", "-s", "-L", "-X", "POST", "--max-time", "1500", "-A", UA,
                 "-o", str(dest), url],
                timeout=1560,
            )
        except subprocess.TimeoutExpired:
            log("curl timeout")
        if dest.exists():
            size = dest.stat().st_size
            log("downloaded bytes:", size)
            if size >= 400_000_000:
                return True
        time.sleep(3)
    return False


async def _tg_fetch(quality, dest):
    import asyncpg
    import requests
    if not DB_URL:
        raise RuntimeError("DATABASE_URL missing")
    conn = await asyncpg.connect(DB_URL)
    try:
        rows = await conn.fetch(
            "SELECT id, series_id, episode_number, quality, file_id, source_message_id "
            "FROM episodes WHERE series_id=$1 AND episode_number=$2",
            SERIES_ID, EPISODE,
        )
    finally:
        await conn.close()
    log("episode rows:", [{
        k: (str(v)[:28] + "..." if k == "file_id" else v)
        for k, v in dict(r).items()
    } for r in rows])
    row = None
    for r in rows:
        d = dict(r)
        if str(d.get("quality")) == str(quality) and d.get("file_id"):
            row = d
            break
    if row is None:
        for r in rows:
            d = dict(r)
            if str(d.get("quality")) == str(quality):
                row = d
                break
    if row is None or not row.get("file_id"):
        raise RuntimeError(f"no file_id for quality {quality}")
    r = requests.get(f"{LOCAL}/bot{TOKEN}/getFile", params={"file_id": row["file_id"]}, timeout=1200)
    log("getFile status:", r.status_code)
    j = r.json()
    if not j.get("ok"):
        raise RuntimeError(str(j)[:300])
    fp = j["result"]["file_path"]
    if not fp.startswith("/"):
        fp = "/var/lib/telegram-bot-api/" + fp
    r2 = subprocess.run(["docker", "cp", f"tba:{fp}", str(dest)], capture_output=True, text=True)
    if r2.returncode != 0:
        if Path(fp).exists():
            shutil.copy(fp, dest)
        else:
            raise RuntimeError("docker cp failed: " + r2.stderr[-300:])
    log("tg fetch", quality, "->", dest, dest.stat().st_size)
    return dest


def fetch_telegram(quality, dest):
    try:
        return asyncio.run(_tg_fetch(quality, dest))
    except Exception as e:
        log("telegram fetch failed:", repr(e))
        return None


def extract_wav(src, dest):
    subprocess.run([
        "ffmpeg", "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(src), "-vn", "-ac", "1", "-ar", str(SR), "-f", "wav", str(dest),
    ], check=True)


def read_mono(path):
    w = wave.open(str(path), "rb")
    d = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32)
    w.close()
    return d


def align(a480, a720, t480):
    """Find the 720 timeline start matching t480 (480 timeline) by audio correlation."""
    seg_s = int((t480 + 8) * SR)
    seg_e = int((t480 + 28) * SR)
    seg = a480[seg_s:seg_e]
    x = a720[::8]
    y = seg[::8]
    c = fftconvolve(x, y[::-1], mode="valid")
    k = int(np.argmax(c))
    coarse_pos = k * 8  # position in a720 where seg starts (480 t+8)
    p0 = coarse_pos - 8 * SR  # estimated clip start on 720
    lo = max(0, p0 - 4000)
    hi = min(len(a720), p0 + len(seg) + 4000)
    c2 = fftconvolve(a720[lo:hi], seg[::-1], mode="valid")
    j = int(np.argmax(c2))
    pos = lo + j  # seg start in a720
    w = a720[pos:pos + len(seg)]
    n = min(len(w), len(seg))
    if n < SR * 5:
        return None, 0.0
    w = w[:n]
    sg = seg[:n]
    corr = float(np.dot(w, sg) / ((np.linalg.norm(w) * np.linalg.norm(sg)) + 1e-9))
    start720 = pos / SR - 8.0
    return start720, corr


def cut_clip(src, start, dest):
    cmd = [
        "ffmpeg", "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(src), "-ss", f"{start:.3f}", "-t", "55",
        "-c:v", "libx264", "-crf", "18", "-preset", "medium",
        "-pix_fmt", "yuv420p", "-r", "25", "-vsync", "cfr",
        "-c:a", "copy", "-movflags", "+faststart", str(dest),
    ]
    log("+", " ".join(cmd))
    subprocess.run(cmd, check=True)


def verify_clip(path):
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
        "-show_entries", "stream=width,height,r_frame_rate,avg_frame_rate,nb_read_frames,codec_name,pix_fmt",
        "-show_entries", "format=duration", "-of", "json", str(path),
    ])
    j = json.loads(out)
    st = j["streams"][0]
    aout = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "a:0",
        "-show_entries", "stream=codec_name,sample_rate,channels,bit_rate",
        "-of", "json", str(path),
    ])
    aj = json.loads(aout)
    aud = (aj.get("streams") or [{}])[0]
    dec = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-f", "null", "-"],
        capture_output=True, text=True,
    )
    return {
        "width": int(st["width"]), "height": int(st["height"]),
        "fps": st.get("r_frame_rate"),
        "nb_read_frames": int(st.get("nb_read_frames") or 0),
        "duration": float(j["format"]["duration"]),
        "video_codec": st.get("codec_name"),
        "pix_fmt": st.get("pix_fmt"),
        "audio_codec": aud.get("codec_name"),
        "audio_rate": aud.get("sample_rate"),
        "audio_channels": aud.get("channels"),
        "decode_errors": (dec.stderr or "").strip()[:400],
    }


def audio_stats(input_args):
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostdin", *input_args, "-vn",
         "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True, text=True,
    )
    t = r.stderr
    mean = re.search(r"mean_volume:\s*(-?[\d.]+) dB", t)
    mx = re.search(r"max_volume:\s*(-?[\d.]+) dB", t)
    r2 = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostdin", *input_args, "-vn",
         "-af", "loudnorm=print_format=summary", "-f", "null", "-"],
        capture_output=True, text=True,
    )
    t2 = r2.stderr
    integ = re.search(r"Input Integrated:\s*(-?[\d.]+) LUFS", t2)
    tp = re.search(r"Input True Peak:\s*(-?[\d.]+) dBTP", t2)
    lra = re.search(r"Input LRA:\s*([\d.]+) LU", t2)
    return {
        "mean_db": float(mean.group(1)) if mean else None,
        "max_db": float(mx.group(1)) if mx else None,
        "integrated_lufs": float(integ.group(1)) if integ else None,
        "true_peak_dbtp": float(tp.group(1)) if tp else None,
        "lra_lu": float(lra.group(1)) if lra else None,
    }


def upload_litterbox(path):
    try:
        r = subprocess.run(
            ["curl", "-s", "-A", UA, "--max-time", "240",
             "-F", "reqtype=fileupload", "-F", "time=72h",
             "-F", f"fileToUpload=@{path}",
             "https://litterbox.catbox.moe/resources/internals/api.php"],
            capture_output=True, text=True, timeout=260,
        )
        out = (r.stdout or "").strip()
        return out if out.startswith("http") else None
    except Exception as e:
        log("litterbox error:", repr(e))
        return None


def upload_0x0(path):
    try:
        r = subprocess.run(
            ["curl", "-s", "-A", UA, "--max-time", "240", "-F", f"file=@{path}",
             "https://0x0.st"],
            capture_output=True, text=True, timeout=260,
        )
        out = (r.stdout or "").strip()
        return out.splitlines()[0].strip() if out.startswith("http") else None
    except Exception as e:
        log("0x0 error:", repr(e))
        return None


def main():
    report = {"label": LABEL, "series_id": SERIES_ID, "episode": EPISODE, "clips": []}
    src720 = Path("/tmp/ch720.mp4")
    src480 = Path("/tmp/ch480.mp4")

    ok = download_temp_720(URL_720, src720)
    if ok:
        try:
            p = probe_video(src720)
            log("720 probe:", p)
            if p["height"] < 720:
                ok = False
        except Exception as e:
            log("720 probe failed:", repr(e))
            ok = False
    if not ok:
        log("temp.sh 720 failed -> telegram fallback")
        got = fetch_telegram(720, src720)
        if not got:
            raise SystemExit("720 master unavailable")
    p720 = probe_video(src720)
    log("720 master:", p720)
    report["source_720"] = p720

    have480 = False
    got = fetch_telegram(480, src480)
    if got:
        try:
            p480 = probe_video(src480)
            log("480 probe:", p480)
            have480 = True
            report["source_480"] = p480
        except Exception as e:
            log("480 probe failed:", repr(e))

    starts = []
    if have480:
        extract_wav(src720, "/tmp/a720.wav")
        extract_wav(src480, "/tmp/a480.wav")
        a720 = read_mono("/tmp/a720.wav")
        a480 = read_mono("/tmp/a480.wav")
        for t480 in CANDIDATES_480:
            start720, corr = align(a480, a720, t480)
            log(f"align t480={t480:.2f} -> t720={start720:.3f} corr={corr:.3f}")
            if start720 is None or corr < 0.5:
                log("WARN low correlation, using t480 as t720")
                start720 = t480
            starts.append((t480, round(start720, 3), corr))
        del a720, a480
    else:
        log("WARN 480 reference unavailable; using candidate times as 720 times")
        for t480 in CANDIDATES_480:
            starts.append((t480, t480, None))

    for idx, (t480, t720, corr) in enumerate(starts, 1):
        dest = OUT / f"{idx:02d}.mp4"
        log(f"--- clip {idx:02d}: t480={t480:.2f} t720={t720:.3f} corr={corr}")
        cut_clip(src720, t720, dest)
        v = verify_clip(dest)
        a_clip = audio_stats(["-i", str(dest)])
        a_src = audio_stats(["-i", str(src720), "-ss", f"{t720:.3f}", "-t", "55"])
        diffs = {}
        for k in ("mean_db", "max_db", "integrated_lufs", "true_peak_dbtp"):
            if a_clip.get(k) is not None and a_src.get(k) is not None:
                diffs[k] = round(a_clip[k] - a_src[k], 2)
        size = dest.stat().st_size
        log(f"clip {idx:02d}: dur={v['duration']:.3f} frames={v['nb_read_frames']} "
            f"{v['width']}x{v['height']} fps={v['fps']} size={size/1e6:.1f}MB "
            f"audio_clip={a_clip} audio_src={a_src} diff={diffs} decode_err={bool(v['decode_errors'])}")
        entry = {
            "n": idx, "file": dest.name, "t480": t480, "start720": t720, "corr": corr,
            "size_bytes": size, **v, "audio_clip": a_clip, "audio_source": a_src,
            "audio_diff": diffs,
        }
        report["clips"].append(entry)

    for e in report["clips"]:
        path = OUT / e["file"]
        url = upload_litterbox(path)
        host = "litterbox"
        if not url:
            url = upload_0x0(path)
            host = "0x0"
        e["url"] = url
        e["url_host"] = host if url else None
        log("upload", e["file"], "->", url)

    report_path = OUT / "report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    log("REPORT " + json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
