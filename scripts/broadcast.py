#!/usr/bin/env python3
"""Broadcast a text message to every user of @Seriestv_Facebook_bot.

Reads user ids from the users table (Neon/Postgres via DATABASE_URL), sends
through the local Bot API server (BOT_API_BASE), throttles ~20 msg/s (50 ms
between sends) and honours 429 retry_after. Users who blocked the bot (403)
are skipped and logged. Progress is stored in table broadcast_log so a re-run
with the same BROADCAST_ID resumes without double-sending.
"""
from __future__ import annotations

import asyncio
import os
import sys
import time
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import asyncpg
import requests

MESSAGE = (
    "\u2705 \u0627\u0644\u062d\u0645\u062f \u0644\u0644\u0647\u060c \u0627\u0644\u0628\u0648\u062a \u0631\u062c\u0639 \u064a\u0639\u0645\u0644 \u0628\u0634\u0643\u0644 \u0637\u0628\u064a\u0639\u064a!\n\n"
    "\U0001f3ac \u0643\u0644 \u0627\u0644\u062d\u0644\u0642\u0627\u062a \u0645\u062a\u0648\u0641\u0631\u0629 \u0627\u0644\u0622\u0646 \u2014 \u0648\u0623\u0643\u062b\u0631 \u0645\u0646 \u062c\u0648\u062f\u0629 (720 \u0648480) \u0644\u062a\u062e\u062a\u0627\u0631 \u0627\u0644\u0623\u0646\u0633\u0628 \u0644\u0643\n"
    "\U0001f680 \u062c\u0631\u0651\u0628 \u0645\u0646 \u062c\u062f\u064a\u062f: \u0627\u0636\u063a\u0637 /start \u0648\u0627\u062e\u062a\u0631 \u062d\u0644\u0642\u062a\u0643\n\n"
    "\U0001f37f \u0645\u0634\u0627\u0647\u062f\u0629 \u0645\u0645\u062a\u0639\u0629 \U0001f339"
)


def build_dsn(url: str) -> tuple[str, str]:
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query))
    sslmode = (query.pop("sslmode", "") or "require").strip().lower()
    query.pop("channel_binding", None)
    query.pop("target_session_attrs", None)
    dsn = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))
    return dsn, sslmode


def send_one(
    session: requests.Session, api: str, token: str, chat_id: int, text: str
) -> tuple[str, str]:
    """Return (status, detail). status: ok | blocked | failed."""
    url = f"{api}/bot{token}/sendMessage"
    payload = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
    for attempt in range(6):
        try:
            resp = session.post(url, json=payload, timeout=40)
        except requests.RequestException as exc:
            if attempt == 5:
                return "failed", f"network: {exc}"
            time.sleep(1.5 * (attempt + 1))
            continue
        if resp.status_code == 200:
            return "ok", ""
        try:
            data = resp.json()
        except ValueError:
            data = {}
        code = int(data.get("error_code", resp.status_code) or resp.status_code)
        desc = str(data.get("description", resp.text[:200]))
        low = desc.lower()
        if code == 429:
            retry_after = float((data.get("parameters") or {}).get("retry_after", 3))
            time.sleep(retry_after + 0.5)
            continue
        if code == 403:
            return "blocked", desc
        if code == 400 and ("deactivated" in low or "chat not found" in low):
            return ("blocked" if "deactivated" in low else "failed"), desc
        if code >= 500:
            time.sleep(2 * (attempt + 1))
            continue
        return "failed", f"{code}: {desc}"
    return "failed", "too many retries"


async def main() -> int:
    token = os.environ.get("BOT_TOKEN", "").strip()
    url = os.environ.get("DATABASE_URL", "").strip()
    if not token or not url:
        print("BOT_TOKEN and DATABASE_URL are required", flush=True)
        return 2
    api = os.environ.get("BOT_API_BASE", "http://127.0.0.1:8081").rstrip("/")
    delay = float(os.environ.get("DELAY_SECONDS", "0.05"))
    dry_run = os.environ.get("DRY_RUN", "").strip().lower() in ("1", "true", "yes")
    limit = int(os.environ.get("LIMIT", "0") or 0)
    broadcast_id = (
        os.environ.get("BROADCAST_ID", "").strip()
        or datetime.now(timezone.utc).strftime("broadcast-%Y%m%d%H%M")
    )

    session = requests.Session()
    if not dry_run:
        me = None
        for _ in range(30):
            try:
                r = session.get(f"{api}/bot{token}/getMe", timeout=10)
                if r.status_code == 200:
                    me = r.json().get("result", {})
                    break
            except requests.RequestException:
                pass
            time.sleep(2)
        print(f"BOT getMe: {me}", flush=True)
        if not me:
            print("Local Bot API server is not responding", flush=True)
            return 3

    dsn, sslmode = build_dsn(url)
    conn = await asyncpg.connect(dsn, ssl=sslmode, timeout=30)
    await conn.execute(
        "CREATE TABLE IF NOT EXISTS broadcast_log (\n"
        "    broadcast_id TEXT NOT NULL,\n"
        "    user_id BIGINT NOT NULL,\n"
        "    status TEXT NOT NULL,\n"
        "    detail TEXT NOT NULL DEFAULT '',\n"
        "    logged_at TEXT NOT NULL,\n"
        "    PRIMARY KEY (broadcast_id, user_id)\n"
        ")"
    )
    users = [int(r["user_id"]) for r in await conn.fetch("SELECT user_id FROM users ORDER BY user_id")]
    done = {
        int(r["user_id"])
        for r in await conn.fetch(
            "SELECT user_id FROM broadcast_log WHERE broadcast_id = $1 AND status IN ('ok','blocked')",
            broadcast_id,
        )
    }
    todo = [u for u in users if u not in done]
    if limit > 0:
        todo = todo[:limit]
    print(
        f"users={len(users)} already_done={len(done)} to_send={len(todo)} dry_run={dry_run} broadcast_id={broadcast_id}",
        flush=True,
    )
    if dry_run:
        await conn.close()
        print(f"BROADCAST_RESULT dry_run total={len(users)} todo={len(todo)}", flush=True)
        return 0

    counts = {"ok": 0, "blocked": 0, "failed": 0}
    failures: list[tuple[int, str]] = []
    batch: list[tuple[int, str, str]] = []
    started = time.time()

    async def flush() -> None:
        if not batch:
            return
        now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        await conn.executemany(
            "INSERT INTO broadcast_log (broadcast_id, user_id, status, detail, logged_at) "
            "VALUES ($1, $2, $3, $4, $5) "
            "ON CONFLICT (broadcast_id, user_id) DO UPDATE SET "
            "status = excluded.status, detail = excluded.detail, logged_at = excluded.logged_at",
            [(broadcast_id, u, s, d, now) for (u, s, d) in batch],
        )
        batch.clear()

    for i, uid in enumerate(todo, 1):
        status, detail = await asyncio.to_thread(send_one, session, api, token, uid, MESSAGE)
        counts[status] = counts.get(status, 0) + 1
        if status == "failed" and len(failures) < 30:
            failures.append((uid, detail))
        batch.append((uid, status, detail[:200]))
        if len(batch) >= 100:
            await flush()
            print(
                f"progress {i}/{len(todo)} ok={counts['ok']} blocked={counts['blocked']} "
                f"failed={counts['failed']} elapsed={int(time.time() - started)}s",
                flush=True,
            )
        await asyncio.sleep(delay)
    await flush()
    await conn.close()
    print(f"FAILURES {failures}", flush=True)
    print(
        f"BROADCAST_RESULT broadcast_id={broadcast_id} total={len(users)} sent={counts['ok']} "
        f"blocked={counts['blocked']} failed={counts['failed']} elapsed={int(time.time() - started)}s",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
