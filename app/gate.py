"""Delivery gate: the single point every episode delivery passes through.

Today the gate allows every request. A future step that must happen before
an episode is sent (for example a reward or verification step) can implement
the same ``DeliveryGate`` protocol and be plugged into ``AppState`` without
touching the catalog, channel storage or database code.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class DeliveryRequest:
    user_id: int
    episode_id: int


class DeliveryGate(Protocol):
    async def allow(self, request: DeliveryRequest) -> bool:
        ...


class AllowAllGate:
    async def allow(self, request: DeliveryRequest) -> bool:
        return True
