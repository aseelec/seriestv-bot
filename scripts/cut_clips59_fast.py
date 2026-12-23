#!/usr/bin/env python3
"""Fast variant: fetch 720 and 480 from the catalog channel via local Bot API,
align windows by audio correlation, cut 10 clips in parallel, verify, no host uploads."""
import asyncio, json, os, re, shutil, subprocess, time, wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from scipy.signal import fftconvolve

LABEL = os.environ.get("LABEL", "clips59")
OUT = Path("out") / LABEL
OUT.mkdir(parents=True, exist_ok=True)
TOKEN = os.environ.get("BOT_TOKEN", "")
DB_URL = os.environ.get("DATABASE_URL", "")
SERIES_ID = int(os.environ.get("SERIES_ID", "2"))
EPISODE = int(os.environ.get("EPISODE", "59"))
LOCAL = os.environ.get("LOCAL_BOT_API", "http://127.0.0.1:8081")
SR = 16000
CANDIDATES_480 = [207.20, 381.78, 598.40, 902.17, 1100.47, 1263.96, 1395.12, 2025.51, 2252.60, 2371.30]


def log(*a):
    print(*a, flush=True)


def probe(path):
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height,r_frame_rate,nb_frames,codec_name",
        "-show_entries", "format=duration", "-of", "json", str(path)])
    j = json.loads(out); st = j["streams"][0]
    return {"width": int(st["width"]), "height": int(st["height"]), "fps": st.get("r_frame_rate"),
            "nb_frames_declared": st.get("nb_frames"), "duration": float(j["format"]["duration"])}


async def _tg(quality, dest):
    import asyncpg, requests
    conn = await asyncpg.connect(DB_URL)
    try:
        rows = await conn.fetch(
            "SELECT id, quality, file_id FROM episodes WHERE series_id=$1 AND episode_number=$2",
            SERIES_ID, EPISODE)
    finally:
        await conn.close()
    log("rows:", [(dict(r).get("id"), dict(r).get("quality"), str(dict(r).get("file_id"))[:20]) for r in rows])
    row = None
    for r in rows:
        d = dict(r)
        if str(d.get("quality")) == str(quality) and d.get("file_id"):
            row = d; break
    if row is None:
        raise RuntimeError(f"no row for quality {quality}")
    r = requests.get(f"{LOCAL}/bot{TOKEN}/getFile", params={"file_id": row["file_id"]}, timeout=1200)
    log("getFile", quality, r.status_code)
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
            raise RuntimeError("docker cp failed: " + r2.stderr[-200:])
    log("fetched", quality, dest, dest.stat().st_size)
    return dest


def fetch(quality, dest):
    return asyncio.run(_tg(quality, dest))


def extract_wav(src, dest):
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
                    "-i", str(src), "-vn", "-ac", "1", "-ar", str(SR), "-f", "wav", str(dest)], check=True)


def read_mono(path):
    w = wave.open(str(path), "rb")
    d = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32)
    w.close()
    return d


def align(a480, a720, t480):
    seg = a480[int((t480 + 8) * SR):int((t480 + 28) * SR)]
    x = a720[::8]; y = seg[::8]
    c = fftconvolve(x, y[::-1], mode="valid")
    k = int(np.argmax(c))
    p0 = k * 8 - 8 * SR
    lo = max(0, p0 - 4000); hi = min(len(a720), p0 + len(seg) + 4000)
    c2 = fftconvolve(a720[lo:hi], seg[::-1], mode="valid")
    j = int(np.argmax(c2)); pos = lo + j
    w = a720[pos:pos + len(seg)]; n = min(len(w), len(seg))
    if n < SR * 5:
        return None, 0.0
    w = w[:n]; sg = seg[:n]
    corr = float(np.dot(w, sg) / ((np.linalg.norm(w) * np.linalg.norm(sg)) + 1e-9))
    return pos / SR - 8.0, corr


def cut(args):
    idx, src, start, dest = args
    cmd = ["ffmpeg", "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
           "-i", str(src), "-ss", f"{start:.3f}", "-t", "55",
           "-c:v", "libx264", "-crf", "18", "-preset", "medium",
           "-pix_fmt", "yuv420p", "-r", "25", "-vsync", "cfr",
           "-c:a", "copy", "-movflags", "+faststart", str(dest)]
    subprocess.run(cmd, check=True)
    return idx


def verify(path):
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
        "-show_entries", "stream=width,height,r_frame_rate,nb_read_frames,codec_name,pix_fmt",
        "-show_entries", "format=duration", "-of", "json", str(path)])
    j = json.loads(out); st = j["streams"][0]
    dec = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-f", "null", "-"],
                         capture_output=True, text=True)
    return {"width": int(st["width"]), "height": int(st["height"]), "fps": st.get("r_frame_rate"),
            "nb_read_frames": int(st.get("nb_read_frames") or 0),
            "duration": float(j["format"]["duration"]), "video_codec": st.get("codec_name"),
            "pix_fmt": st.get("pix_fmt"), "decode_errors": (dec.stderr or "").strip()[:300]}


def astats(args):
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", *args, "-vn", "-af", "volumedetect",
                        "-f", "null", "-"], capture_output=True, text=True)
    mean = re.search(r"mean_volume:\s*(-?[\d.]+) dB", r.stderr)
    mx = re.search(r"max_volume:\s*(-?[\d.]+) dB", r.stderr)
    r2 = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", *args, "-vn",
                         "-af", "loudnorm=print_format=summary", "-f", "null", "-"],
                        capture_output=True, text=True)
    integ = re.search(r"Input Integrated:\s*(-?[\d.]+) LUFS", r2.stderr)
    tp = re.search(r"Input True Peak:\s*(-?[\d.]+) dBTP", r2.stderr)
    return {"mean_db": float(mean.group(1)) if mean else None, "max_db": float(mx.group(1)) if mx else None,
            "integrated_lufs": float(integ.group(1)) if integ else None,
            "true_peak_dbtp": float(tp.group(1)) if tp else None}


def main():
    report = {"label": LABEL, "clips": []}
    s720 = Path("/tmp/ch720.mp4"); s480 = Path("/tmp/ch480.mp4")
    fetch(720, s720)
    p720 = probe(s720); log("720:", p720); report["source_720"] = p720
    fetch(480, s480)
    p480 = probe(s480); log("480:", p480); report["source_480"] = p480
    extract_wav(s720, "/tmp/a720.wav"); extract_wav(s480, "/tmp/a480.wav")
    a720 = read_mono("/tmp/a720.wav"); a480 = read_mono("/tmp/a480.wav")
    starts = []
    for t480 in CANDIDATES_480:
        st, corr = align(a480, a720, t480)
        log(f"align {t480:.2f} -> {st:.3f} corr={corr:.3f}")
        if st is None or corr < 0.5:
            st = t480
        starts.append((t480, round(st, 3), corr))
    del a720, a480
    jobs = [(i, s720, starts[i - 1][1], OUT / f"{i:02d}.mp4") for i in range(1, 11)]
    with ThreadPoolExecutor(max_workers=3) as ex:
        list(ex.map(cut, jobs))
    for i in range(1, 11):
        dest = OUT / f"{i:02d}.mp4"
        v = verify(dest)
        ac = astats(["-i", str(dest)])
        asrc = astats(["-i", str(s720), "-ss", f"{starts[i-1][1]:.3f}", "-t", "55"])
        entry = {"n": i, "file": dest.name, "t480": starts[i-1][0], "start720": starts[i-1][1],
                 "corr": starts[i-1][2], "size_bytes": dest.stat().st_size, **v,
                 "audio_clip": ac, "audio_source": asrc}
        log("clip", i, entry)
        report["clips"].append(entry)
    (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    log("REPORT " + json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
