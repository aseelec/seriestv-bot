from __future__ import annotations

from typing import Any

from aiogram import Router

# Contest join-gate removed (owner request, 31 Dec 2026).
# The module keeps its public names so the rest of the app keeps working,
# but the gate is permanently off and no referral link is shown anywhere.


async def gate_enabled(state: Any) -> bool:
    return False


async def is_verified(state: Any, user_id: int) -> bool:
    return False


async def mark_verified(state: Any, user_id: int) -> None:  # pragma: no cover
    return None


async def show_gate(state: Any, user_id: int, message: Any, episode_id: int) -> None:  # pragma: no cover
    return None


class WyGateMiddleware:
    """Pass-through: no gate."""

    def __init__(self, state: Any) -> None:
        self.state = state

    async def __call__(self, handler, event, data):  # noqa: ANN001
        return await handler(event, data)


def build_wy_gate_router(state: Any) -> Router:
    return Router(name="wy_gate_removed")
