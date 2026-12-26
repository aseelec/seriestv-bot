from __future__ import annotations

import logging
import secrets
from datetime import timedelta

from fastapi import FastAPI, Query
from fastapi.responses import JSONResponse

from .db import parse_iso, to_iso, utcnow
from .delivery import deliver_episode
from .state import AppState

log = logging.getLogger(__name__)

TOKEN_TTL_MINUTES = 30
MINI_APP_BASE = "https://t.me/Seriestv_Facebook_bot/App"

TABLE_SQL = (
    "CREATE TABLE IF NOT EXISTS ad_tokens ("
    "token TEXT PRIMARY KEY, user_id BIGINT NOT NULL, episode_id BIGINT NOT NULL, "
    "created_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'new')"
)

HEADERS = {"Access-Control-Allow-Origin": "*", "Cache-Control": "no-store"}


async def ensure_table(state: AppState) -> None:
    """Create the token table on whichever backend the bot runs on."""
    await state.db._run(TABLE_SQL)


async def create_token(state: AppState, user_id: int, episode_id: int) -> str:
    """One short-lived token per ad attempt: it authorises exactly one delivery."""
    token = secrets.token_urlsafe(12)
    await state.db._run(
        "INSERT INTO ad_tokens (token, user_id, episode_id, created_at, status) "
        "VALUES (?, ?, ?, ?, 'new')",
        (token, user_id, episode_id, to_iso()),
    )
    return token


def ad_link(token: str) -> str:
    return f"{MINI_APP_BASE}?startapp={token}"


async def _take(state: AppState, token: str) -> dict | None:
    """Return the token's row and mark it used, so it can never be replayed."""
    row = await state.db._fetchone(
        "SELECT * FROM ad_tokens WHERE token = ? AND status = 'new'", (token,)
    )
    if row is None:
        return None
    await state.db._run(
        "UPDATE ad_tokens SET status = 'used' WHERE token = ? AND status = 'new'",
        (token,),
    )
    return row


def _is_expired(row: dict) -> bool:
    try:
        created = parse_iso(str(row["created_at"]))
    except Exception:  # noqa: BLE001 - a bad timestamp must not crash a request
        return True
    return utcnow() - created > timedelta(minutes=TOKEN_TTL_MINUTES)


async def _deliver(state: AppState, token: str, *, reason: str) -> JSONResponse:
    row = await _take(state, token)
    if row is None:
        return JSONResponse({"ok": False, "error": "invalid_token"}, status_code=404, headers=HEADERS)
    if _is_expired(row):
        return JSONResponse({"ok": False, "error": "expired"}, status_code=410, headers=HEADERS)
    episode = await state.db.get_episode(int(row["episode_id"]))
    if episode is None:
        return JSONResponse({"ok": False, "error": "episode_missing"}, status_code=404, headers=HEADERS)
    try:
        result = await deliver_episode(state, int(row["user_id"]), episode)
    except Exception:  # noqa: BLE001 - report, never fail the request on a user's ad
        log.exception("ad delivery crashed user=%s token=%s", row["user_id"], token)
        return JSONResponse({"ok": False, "error": "delivery_failed"}, status_code=500, headers=HEADERS)
    log.info(
        "ad delivery reason=%s user=%s episode=%s ok=%s detail=%s",
        reason,
        row["user_id"],
        row["episode_id"],
        result.ok,
        result.reason,
    )
    if not result.ok:
        return JSONResponse({"ok": False, "error": result.reason}, status_code=409, headers=HEADERS)
    return JSONResponse({"ok": True}, headers=HEADERS)


def register_routes(app: FastAPI, state: AppState) -> None:
    @app.get("/ad/done")
    async def ad_done(token: str = Query(...)) -> JSONResponse:
        """The Mini App reports a finished rewarded ad: send the episode."""
        return await _deliver(state, token, reason="completed")

    @app.get("/ad/skip")
    async def ad_skip(token: str = Query(...)) -> JSONResponse:
        """No ad was available (or it errored): send the episode without one."""
        return await _deliver(state, token, reason="unavailable")
