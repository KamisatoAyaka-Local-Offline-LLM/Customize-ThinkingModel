"""Vtuber body: VTube Studio output (Phase 3 first external-tool body).

VTube Studio exposes a WebSocket API (default port 8001) that we drive
from Ayaka's expression events:

- speech  -> "TextRequestId" API: VTS moves the model's lips while a
             message is "being spoken" (viseme lipsync)
- mood    -> hotkey triggers: map Ayaka's dimensional mood to VTS
             expression hotkeys (set up in VTS by the user)
- state   -> can also inject TTS through VTS's built-in TTS pipe

This body connects as an authenticated VTS plugin ("Ayaka Core") and
falls back to a no-op with a log line when VTube Studio isn't running —
the core is never blocked by a missing body.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Optional

from ..event_bus import EventBus
from ..events import ExpressionEvent

log = logging.getLogger(__name__)

VTS_DEFAULT_URL = "ws://127.0.0.1:8001"
PLUGIN_NAME = "Ayaka Core"
DEVELOPER = "KamisatoAyaka-Local-Offline-LLM"
AUTH_TOKEN_FILE = "data/vts_auth_token.txt"  # resolved relative to CWD or data_dir

# Ayaka mood -> user-configured VTS hotkey id. Users record hotkeys in
# VTube Studio named e.g. "AyakaHappy" and map them here.
MOOD_HOTKEYS = {
    "serene": "AyakaSerene",
    "happy": "AyakaHappy",
    "melancholic": "AyakaMelancholic",
    "worried": "AyakaWorried",
    "excited": "AyakaExcited",
    "flustered": "AyakaFlustered",
}


class VTubeStudioBody:
    name = "vtuber"

    def __init__(self, url: str = VTS_DEFAULT_URL, auth_token: Optional[str] = None,
                 token_file: Optional[str] = None) -> None:
        self.url = url
        self._auth_token = auth_token
        self._token_file = token_file or AUTH_TOKEN_FILE
        self._ws = None
        self._unsub = None
        self._request_counter = 0
        self._pending: dict = {}
        self._recv_task: Optional[asyncio.Task] = None
        self._connected = asyncio.Event()
        self._stopped = False
        self._last_lipsync_id: Optional[str] = None

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------

    def attach(self, core) -> None:
        bus: EventBus = core.bus
        self._unsub = bus.subscribe(self.on_event, event_type=ExpressionEvent)
        # connect in the background; VTS may not be running yet
        loop = asyncio.get_event_loop()
        loop.create_task(self._connect_loop())

    def detach(self) -> None:
        self._stopped = True
        if self._unsub:
            self._unsub()
        if self._recv_task:
            self._recv_task.cancel()

    async def _connect_loop(self) -> None:
        """Retry connection to VTube Studio in the background."""
        while not self._stopped:
            try:
                await self._connect()
                self._connected.set()
                return
            except Exception as exc:
                log.debug("VTube Studio not reachable (%s); retrying", exc)
                await asyncio.sleep(10)

    async def _connect(self) -> None:
        import websockets

        self._ws = await websockets.connect(self.url)
        self._recv_task = asyncio.get_event_loop().create_task(self._recv_loop())
        await self._authenticate()

    # ------------------------------------------------------------------
    # VTS protocol
    # ------------------------------------------------------------------

    async def _send_request(self, message_type: str, data: Optional[dict] = None,
                            await_response: bool = True) -> Optional[dict]:
        if self._ws is None:
            return None
        self._request_counter += 1
        request_id = f"ayaka_{self._request_counter}"
        payload = {
            "apiName": "VTubeStudioPublicAPI",
            "messageType": message_type,
            "requestID": request_id,
            "data": data or {},
        }
        await self._ws.send(json.dumps(payload))
        if not await_response:
            return None
        future = asyncio.get_event_loop().create_future()
        self._pending[request_id] = future
        try:
            return await asyncio.wait_for(future, timeout=5)
        except asyncio.TimeoutError:
            self._pending.pop(request_id, None)
            return None

    async def _recv_loop(self) -> None:
        try:
            while True:
                raw = await self._ws.recv()
                msg = json.loads(raw)
                request_id = msg.get("requestID")
                if request_id and request_id in self._pending:
                    future = self._pending.pop(request_id)
                    if not future.done():
                        future.set_result(msg)
        except Exception as exc:
            log.debug("VTS connection closed: %s", exc)
            self._connected.clear()

    async def _authenticate(self) -> None:
        # Token flow: try stored token; if rejected, request a new one
        token = self._auth_token or self._read_stored_token()
        if token:
            resp = await self._send_request("AuthenticationRequest", {
                "pluginName": PLUGIN_NAME,
                "pluginDeveloper": DEVELOPER,
                "authenticationToken": token,
            })
            if resp and resp.get("messageType") == "AuthenticationResponse":
                data = resp.get("data", {})
                if data.get("authenticated"):
                    log.info("VTube Studio authenticated (stored token)")
                    return
        # request a fresh token (VTS shows a consent popup)
        resp = await self._send_request("AuthenticationTokenRequest", {
            "pluginName": PLUGIN_NAME,
            "pluginDeveloper": DEVELOPER,
        })
        if resp and resp.get("messageType") == "AuthenticationTokenResponse":
            token = resp.get("data", {}).get("authenticationToken")
            if token:
                self._auth_token = token
                self._store_token(token)
                resp = await self._send_request("AuthenticationRequest", {
                    "pluginName": PLUGIN_NAME,
                    "pluginDeveloper": DEVELOPER,
                    "authenticationToken": token,
                })
                if resp and resp.get("data", {}).get("authenticated"):
                    log.info("VTube Studio authenticated (new token)")
                    return
        log.warning("VTube Studio authentication failed; vtuber body inactive")

    def _read_stored_token(self) -> Optional[str]:
        try:
            from pathlib import Path

            p = Path(self._token_file)
            if p.exists():
                return p.read_text(encoding="utf-8").strip()
        except Exception:
            pass
        return None

    def _store_token(self, token: str) -> None:
        try:
            from pathlib import Path

            p = Path(self._token_file)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(token, encoding="utf-8")
        except Exception:
            log.debug("could not store VTS auth token", exc_info=True)

    # ------------------------------------------------------------------
    # event handling
    # ------------------------------------------------------------------

    async def on_event(self, event: ExpressionEvent) -> None:
        if event.kind == "speech" and isinstance(event.content, str):
            await self._speak_lipsync(event.content)
        elif event.kind == "expression":
            mood = (event.metadata or {}).get("mood", {}).get("mood")
            if mood:
                await self._trigger_mood_hotkey(mood)

    async def _speak_lipsync(self, text: str) -> None:
        """Drive VTS lipsync while 'speaking' the text."""
        if not self._connected.is_set() or self._ws is None:
            return
        # stop any in-flight lipsync first
        if self._last_lipsync_id:
            await self._send_request("TextStopStopping", {"textId": self._last_lipsync_id},
                                     await_response=False)
        self._last_lipsync_id = None
        # estimate duration from the TTS length (roughly 14 chars/sec for CJK+EN mix)
        duration_ms = min(30000, max(2000, int(len(text) / 14 * 1000)))
        resp = await self._send_request("TextStartRequest", {
            "text": text,
            "speaker": "Ayaka",
            "durationMS": duration_ms,
            "soundFile": "",  # no audio file: pure viseme lipsync
        })
        if resp and resp.get("messageType") == "TextStartResponse":
            self._last_lipsync_id = resp.get("data", {}).get("textId")

    async def _trigger_mood_hotkey(self, mood: str) -> None:
        hotkey_id = MOOD_HOTKEYS.get(mood)
        if hotkey_id and self._connected.is_set():
            await self._send_request("HotkeyTriggerRequest", {"hotkeyID": hotkey_id},
                                     await_response=False)
