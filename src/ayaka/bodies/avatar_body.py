"""Avatar body: an interactive window Ayaka "lives" in (video output).

A Tkinter window shows Ayaka's state — name plate, mood, current
speech subtitle, animated indicator — driven by ExpressionEvents.
Runs Tk in a dedicated thread with its own event pump so it never
blocks the asyncio core. This is the lightweight v1 of the vtuber
body; VTube Studio / Live2D integration replaces it behind the same
ExpressionEvent contract.

Also exposes a text-entry box so the user can talk to Ayaka directly
from the avatar window (input side of the interactive experience).
"""

from __future__ import annotations

import logging
import queue
import threading
from typing import Optional

from ..event_bus import EventBus
from ..events import ExpressionEvent, PerceptionEvent

log = logging.getLogger(__name__)

MOOD_COLORS = {
    "serene": "#a8d8ea", "happy": "#ffe6a8", "melancholic": "#c3b8e0",
    "worried": "#f0c8a8", "excited": "#ffb8c8", "flustered": "#ffd0d0",
}

MOOD_FACES = {
    "serene": "( ‵▽′)ゞ", "happy": "(◕‿◕✿)", "melancholic": "(╥﹏╥)",
    "worried": "(・–・;)", "excited": "(*≧▽≦)", "flustered": "(⁄ ⁄>⁄ ▽ ⁄<⁄ ⁄)",
}


class AvatarBody:
    name = "avatar"

    def __init__(self, window_title: str = "Ayaka — 神里綾華") -> None:
        self._ui_queue: "queue.Queue[dict]" = queue.Queue()
        self._unsub = None
        self._thread: Optional[threading.Thread] = None
        self._window_title = window_title

    # --- lifecycle ---

    def attach(self, core) -> None:
        bus: EventBus = core.bus
        self._unsub = bus.subscribe(self.on_event, event_type=ExpressionEvent)
        # route avatar text-box input back into the core
        self._input_router = _AvatarInputRouter(core)
        self._thread = threading.Thread(target=self._tk_main, daemon=True)
        self._thread.start()

    def detach(self) -> None:
        if self._unsub:
            self._unsub()
        self._ui_queue.put({"type": "quit"})

    # --- event handling (asyncio side) ---

    async def on_event(self, event: ExpressionEvent) -> None:
        payload = {"type": event.kind, "content": event.content, "metadata": event.metadata}
        self._ui_queue.put(payload)

    # --- Tk side (own thread) ---

    def _tk_main(self) -> None:
        try:
            import tkinter as tk
        except ImportError:
            log.info("tkinter unavailable; avatar body disabled")
            return
        root = tk.Tk()
        root.title(self._window_title)
        root.configure(bg="#1d1f2b", padx=16, pady=12)
        root.geometry("420x340")

        face = tk.Label(root, text=MOOD_FACES["serene"], font=("Segoe UI Emoji", 44),
                        bg="#1d1f2b", fg="#e8ecff")
        face.pack(pady=(8, 4))

        nameplate = tk.Label(root, text="Kamisato Ayaka · 白鷺の姫君",
                             font=("Segoe UI", 12, "bold"), bg="#1d1f2b", fg="#9db8e8")
        nameplate.pack()

        subtitle = tk.Label(root, text="…", font=("Segoe UI", 11), bg="#1d1f2b",
                            fg="#dfe4f5", wraplength=380, justify="left", height=4)
        subtitle.pack(pady=10, fill="x")

        status = tk.Label(root, text="", font=("Segoe UI", 9), bg="#1d1f2b", fg="#7a84a8")
        status.pack()

        entry = tk.Entry(root, font=("Segoe UI", 11), bg="#2a2d3d", fg="#e8ecff",
                         insertbackground="#e8ecff", relief="flat")
        entry.pack(fill="x", pady=(8, 4), ipady=6)
        entry.bind("<Return>", lambda e: self._submit(entry))

        hint = tk.Label(root, text="type and press Enter to speak with Ayaka",
                        font=("Segoe UI", 8), bg="#1d1f2b", fg="#5a628a")
        hint.pack()

        def pump() -> None:
            try:
                while True:
                    msg = self._ui_queue.get_nowait()
                    if msg["type"] == "quit":
                        root.destroy()
                        return
                    elif msg["type"] == "text":
                        subtitle.config(text=str(msg["content"])[:400])
                    elif msg["type"] == "speech":
                        face.config(text=MOOD_FACES.get("happy", "(◕‿◕✿)"))
                    elif msg["type"] == "expression":
                        mood = (msg.get("metadata") or {}).get("mood", {}).get("mood", "serene")
                        face.config(text=MOOD_FACES.get(mood, MOOD_FACES["serene"]))
                        root.configure(bg=MOOD_COLORS.get(mood, "#1d1f2b"))
                    elif msg["type"] == "state":
                        status.config(text=str(msg["content"]))
            except queue.Empty:
                pass
            root.after(100, pump)

        pump()
        try:
            root.mainloop()
        except tk.TclError:
            pass

    def _submit(self, entry) -> None:
        text = entry.get().strip()
        entry.delete(0, "end")
        if text and self._input_router is not None:
            self._input_router.submit(text)


class _AvatarInputRouter:
    """Feeds avatar text-box input back into the core as perceptions."""

    def __init__(self, core) -> None:
        self._core = core

    def submit(self, text: str) -> None:
        import asyncio

        event = PerceptionEvent(type="text", content=text, source="avatar")
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                asyncio.ensure_future(self._core.perceive(event))
        except RuntimeError:
            log.warning("avatar input dropped: no running event loop")
