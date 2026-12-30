"""In-process asyncio event bus (confirmed decision: single machine, in-process)."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable, Dict, List

from .events import ExpressionEvent, PerceptionEvent

log = logging.getLogger(__name__)

Handler = Callable[[Any], Awaitable[None]]


class EventBus:
    """Simple publish/subscribe bus.

    Subscribers can filter by event type or by channel. Handlers run as
    asyncio tasks; exceptions are logged, never propagated to publishers.
    """

    def __init__(self) -> None:
        self._subs: List[dict] = []
        self._queue: asyncio.Queue = asyncio.Queue()
        self._task: asyncio.Task | None = None

    def subscribe(self, handler: Handler, *, event_type: type | None = None,
                  channel: str | None = None) -> Callable[[], None]:
        """Register a handler; returns an unsubscribe callable."""
        entry = {"handler": handler, "event_type": event_type, "channel": channel}
        self._subs.append(entry)

        def unsub() -> None:
            try:
                self._subs.remove(entry)
            except ValueError:
                pass

        return unsub

    async def publish(self, event: Any) -> None:
        await self._queue.put(event)

    def publish_nowait(self, event: Any) -> None:
        self._queue.put_nowait(event)

    async def run(self) -> None:
        """Dispatch loop; run as a background task for the core's lifetime."""
        while True:
            event = await self._queue.get()
            try:
                await self._dispatch(event)
            except Exception:
                log.exception("error dispatching %r", event)
            finally:
                self._queue.task_done()

    async def _dispatch(self, event: Any) -> None:
        for entry in list(self._subs):
            if entry["event_type"] is not None and not isinstance(event, entry["event_type"]):
                continue
            channel = getattr(event, "channel", None)
            if entry["channel"] is not None and channel != entry["channel"]:
                continue
            try:
                await entry["handler"](event)
            except Exception:
                log.exception("handler error on %r", event)

    async def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self.run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
