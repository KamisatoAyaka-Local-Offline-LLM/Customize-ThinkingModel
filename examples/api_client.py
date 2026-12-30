"""Example external client for the Ayaka hub API.

Zero external dependencies (urllib + the stdlib websockets fallback is
httpx-free; WS needs `pip install websockets`). Copy this file into any
project that wants to talk to a running Ayaka hub.

Usage:
    from api_client import AyakaClient
    client = AyakaClient("http://127.0.0.1:8900", api_key="key1")
    print(client.health())
    print(client.chat("Hello Ayaka!")["reply"])
"""

from __future__ import annotations

import asyncio
import json
import urllib.parse
import urllib.request
from typing import Any, AsyncIterator, Dict, Iterator, Optional


class AyakaClient:
    def __init__(self, base_url: str = "http://127.0.0.1:8900",
                 api_key: Optional[str] = None, timeout: float = 120.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    # ------------------------------------------------------------------
    # REST
    # ------------------------------------------------------------------

    def _request(self, method: str, path: str, body: Optional[dict] = None) -> Dict[str, Any]:
        url = self.base_url + path
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["X-Api-Key"] = self.api_key
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def info(self) -> Dict[str, Any]:
        return self._request("GET", "/")

    def health(self) -> Dict[str, Any]:
        return self._request("GET", "/health")

    def chat(self, text: str, source: str = "external") -> Dict[str, Any]:
        """One-shot chat. Returns {'reply', 'turn', 'ts'}."""
        return self._request("POST", "/chat", {"text": text, "source": source})

    def memories(self, query: str = "", top_k: int = 10) -> Dict[str, Any]:
        params = f"?top_k={top_k}" + (f"&query={urllib.parse.quote(query)}" if query else "")
        return self._request("GET", "/memories" + params)

    def remember(self, text: str, kind: str = "episodic") -> Dict[str, Any]:
        return self._request("POST", "/remember", {"text": text, "kind": kind})

    def set_fact(self, key: str, value: str) -> Dict[str, Any]:
        return self._request("POST", "/set_fact", {"key": key, "value": value})

    def consolidate(self) -> Dict[str, Any]:
        return self._request("POST", "/consolidate")

    def reset(self) -> Dict[str, Any]:
        return self._request("POST", "/reset")

    # ------------------------------------------------------------------
    # WebSocket streaming
    # ------------------------------------------------------------------

    async def chat_stream(self, text: str) -> AsyncIterator[Dict[str, Any]]:
        """Send one message; yield expression events until 'done'."""
        import websockets

        ws_url = self.base_url.replace("http", "ws") + "/ws"
        if self.api_key:
            ws_url += f"?api_key={urllib.parse.quote(self.api_key)}"
        async with websockets.connect(ws_url) as ws:
            await ws.send(text)
            while True:
                msg = json.loads(await ws.recv())
                yield msg
                if msg.get("kind") == "done":
                    break

    async def stream_events(self) -> AsyncIterator[Dict[str, Any]]:
        """Connect and yield every event from the server forever (e.g. to
        mirror Ayaka's expressions into another frontend)."""
        import websockets

        ws_url = self.base_url.replace("http", "ws") + "/ws"
        if self.api_key:
            ws_url += f"?api_key={urllib.parse.quote(self.api_key)}"
        async with websockets.connect(ws_url) as ws:
            # keep the connection open by responding to pings; just yield
            while True:
                msg = json.loads(await ws.recv())
                yield msg

    # convenience sync wrapper for one streaming exchange
    def chat_stream_sync(self, text: str) -> list:
        async def collect() -> list:
            out = []
            async for ev in self.chat_stream(text):
                out.append(ev)
            return out
        return asyncio.run(collect())


if __name__ == "__main__":
    import sys

    base = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8900"
    key = sys.argv[2] if len(sys.argv) > 2 else None
    client = AyakaClient(base, api_key=key)
    print("info:   ", json.dumps(client.info(), ensure_ascii=False)[:120])
    print("health: ", json.dumps(client.health(), ensure_ascii=False)[:120])
    text = sys.argv[3] if len(sys.argv) > 3 else "Hello Ayaka, who are you?"
    r = client.chat(text)
    print("turn:   ", r["turn"])
    print("reply:  ", r["reply"][:300])
    print("events: ", [e["kind"] for e in client.chat_stream_sync("Tell me more.")])
