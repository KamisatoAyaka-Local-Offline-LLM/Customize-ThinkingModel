"""Text body: prints Ayaka's replies. Always available."""

from __future__ import annotations

from typing import Optional

from ..event_bus import EventBus
from ..events import ExpressionEvent


class TextBody:
    name = "text"

    def __init__(self, prefix: str = "Ayaka") -> None:
        self.prefix = prefix
        self._unsub = None

    def attach(self, core) -> None:
        bus: EventBus = core.bus
        self._unsub = bus.subscribe(self.on_event, event_type=ExpressionEvent)

    def detach(self) -> None:
        if self._unsub:
            self._unsub()

    async def on_event(self, event: ExpressionEvent) -> None:
        if event.kind == "text" and isinstance(event.content, str):
            print(f"\n{self.prefix}: {event.content}\n")
