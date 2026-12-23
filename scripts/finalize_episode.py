#!/usr/bin/env python3
"""Register an already-uploaded channel message as an episode and notify subscribers.

Also deletes stray channel messages named in DELETE_MESSAGE_IDS.
Env: BOT_TOKEN, CHANNEL_ID, DATABASE_URL (secrets); SERIES_ID, EPISODE_NUMBER, QUALITY,
MESSAGE_ID, FILE_ID, CAPTION, DELETE_MESSAGE_IDS.
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import upload_episode as ue  # noqa: E402


def main() -> None:
    ids = os.environ.get("DELETE_MESSAGE_IDS", "").strip()
    for raw in [x.strip() for x in ids.split(",") if x.strip()]:
        r = requests.post(
            f"{ue.API}/deleteMessage",
            data={"chat_id": ue.CHANNEL_ID, "message_id": int(raw)},
            timeout=60,
        )
        print("deleteMessage", raw, r.status_code, r.text[:200], flush=True)

    series_id = int(os.environ["SERIES_ID"])
    episode_number = int(os.environ["EPISODE_NUMBER"])
    result = {
        "quality": os.environ.get("QUALITY", "480"),
        "message_id": int(os.environ["MESSAGE_ID"]),
        "file_id": os.environ.get("FILE_ID", ""),
        "caption": os.environ.get("CAPTION", ""),
    }
    asyncio.run(ue.register_and_notify(series_id, episode_number, [result]))


if __name__ == "__main__":
    main()
