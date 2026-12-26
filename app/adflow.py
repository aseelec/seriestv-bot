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
    "created_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'new', "
    "screen_msg_id BIGINT, gate_msg_id BIGINT)"
)

FAREWELL_TEXT = "\U0001F37F \u0645\u0634\u0627\u0647\u062f\u0629 \u0645\u0645\u062a\u0639\u0629!\n\n\u0627\u0636\u063a\u0637 /start \u0625\u0630\u0627 \u0623\u0631\u062f\u062a \u0627\u0644\u0631\u062c\u0648\u0639 \u0644\u0644\u0642\u0627\u0626\u0645\u0629 \u0627\u0644\u0631\u0626\u064a\u0633\u064a\u0629"

NOT_DONE_TEXT = (
    "\u0645\u0627 \u0643\u0645\u0644\u062a \u0627\u0644\u0625\u0639\u0644\u0627\u0646 \U0001F90F\n\n"
    "\u0644\u0627\u0632\u0645 \u062a\u0634\u0627\u0647\u062f \u0627\u0644\u0625\u0639\u0644\u0627\u0646 \u0644\u0644\u0646\u0647\u0627\u064a\u0629 \u0639\u0634\u0627\u0646 \u062a\u0648\u0635\u0644\u0643 \u0627\u0644\u062d\u0644\u0642\u0629"
)
RETRY_TEXT = "\u25B6\ufe0f \u0634\u0627\u0647\u062f \u0645\u0631\u0629 \u0623\u062e\u0631\u0649"

HEADERS = {"Access-Control-Allow-Origin": "*", "Cache-Control": "no-store"}


async def ensure_table(state: AppState) -> None:
    """Create the token table on whichever backend the bot runs on."""
    await state.db._run(TABLE_SQL)
    for column in ("screen_msg_id", "gate_msg_id"):
        try:
            await state.db._run(f"ALTER TABLE ad_tokens ADD COLUMN {column} BIGINT")
        except Exception:  # noqa: BLE001 - the column already exists
            pass


async def create_token(
    state: AppState,
    user_id: int,
    episode_id: int,
    screen_msg_id: int | None = None,
    gate_msg_id: int | None = None,
) -> str:
    """One short-lived token per ad attempt: it authorises exactly one delivery."""
    token = secrets.token_urlsafe(12)
    await state.db._run(
        "INSERT INTO ad_tokens (token, user_id, episode_id, created_at, status, "
        "screen_msg_id, gate_msg_id) VALUES (?, ?, ?, ?, 'new', ?, ?)",
        (token, user_id, episode_id, to_iso(), screen_msg_id, gate_msg_id),
    )
    return token


async def set_gate_message(state: AppState, token: str, message_id: int) -> None:
    await state.db._run(
        "UPDATE ad_tokens SET gate_msg_id = ? WHERE token = ?", (message_id, token)
    )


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


async def _clear_screens(state: AppState, row: dict, user_id: int) -> None:
    for key in ("screen_msg_id", "gate_msg_id"):
        mid = row.get(key) if isinstance(row, dict) else None
        if mid:
            try:
                await state.bot.delete_message(chat_id=user_id, message_id=int(mid))
            except Exception:  # noqa: BLE001 - a screen already gone is fine
                pass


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

    # The episode is in the chat: clear the quality screen and the ad screen,
    # and send the same farewell the direct path sends.
    user_id = int(row["user_id"])
    await _clear_screens(state, row, user_id)
    try:
        await state.bot.send_message(chat_id=user_id, text=FAREWELL_TEXT)
    except Exception:  # noqa: BLE001 - the episode itself already went
        pass
    try:
        import asyncio

        from . import adex

        asyncio.create_task(adex.send_adex_ad_by_id(state, user_id))
    except Exception:  # noqa: BLE001
        pass
    return JSONResponse({"ok": True}, headers=HEADERS)


async def _closed(state: AppState, token: str) -> JSONResponse:
    """The user closed the ad before the end: no episode, but clear the screens
    and offer the same token again."""
    row = await state.db._fetchone(
        "SELECT * FROM ad_tokens WHERE token = ? AND status = 'new'", (token,)
    )
    if row is None:
        return JSONResponse({"ok": False, "error": "invalid_token"}, status_code=404, headers=HEADERS)
    if _is_expired(row):
        return JSONResponse({"ok": False, "error": "expired"}, status_code=410, headers=HEADERS)

    user_id = int(row["user_id"])
    await _clear_screens(state, row, user_id)

    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=RETRY_TEXT, url=ad_link(token))]]
    )
    try:
        sent = await state.bot.send_message(
            chat_id=user_id, text=NOT_DONE_TEXT, reply_markup=keyboard
        )
        await state.db._run(
            "UPDATE ad_tokens SET gate_msg_id = ?, screen_msg_id = NULL WHERE token = ?",
            (int(sent.message_id), token),
        )
    except Exception:  # noqa: BLE001
        log.exception("could not send not-done message user=%s", user_id)
    return JSONResponse({"ok": True}, headers=HEADERS)


def register_routes(app: FastAPI, state: AppState) -> None:
    @app.get("/ad/done")
    async def ad_done(token: str = Query(...)) -> JSONResponse:
        """The Mini App reports a finished rewarded ad: send the episode."""
        return await _deliver(state, token, reason="completed")

    @app.get("/ad/closed")
    async def ad_closed(token: str = Query(...)) -> JSONResponse:
        """The Mini App reports the user closed the ad early."""
        return await _closed(state, token)

    @app.get("/ad/skip")
    async def ad_skip(token: str = Query(...)) -> JSONResponse:
        """No ad was available (or it errored): send the episode without one."""
        return await _deliver(state, token, reason="unavailable")
