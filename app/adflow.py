"""Ad flow removed: the Mini App ad gate and AdsGram block are gone.

Episodes are delivered directly. This module stays only so older imports
keep working; it starts no server routes and never sends an ad.
"""

from __future__ import annotations


async def create_token(*args, **kwargs):
    raise RuntimeError("ad flow disabled")


async def set_gate_message(*args, **kwargs):
    return None


def ad_link(token: str) -> str:
    return ""


def register_routes(app, state) -> None:
    return None
