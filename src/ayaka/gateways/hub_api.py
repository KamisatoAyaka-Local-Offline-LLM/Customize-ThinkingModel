"""FastAPI hub gateway: the external API for taking Ayaka anywhere.

This is the API other apps, bots, frontends, and integrations talk to
(roadmap Phase 2, completed as the external interface):

  Authentication (when hub_api_keys is configured):
    X-Api-Key: <key>            — header (REST + WebSocket)

  Endpoints:
    GET  /                     — service info (no auth)
    GET  /health               — provider/memory/mood status
    POST /chat                 — one-shot message -> reply (+ turn id)
    WS   /ws                   — streaming chat; all expression events
                                 pushed as JSON with turn ids + 'done'
    GET  /memories             — inspect long-term memory & facts
    POST /remember             — store a long-term memory (external)
    POST /set_fact             — store/update a user fact (external)
    POST /consolidate          — trigger session 'sleep'
    POST /reset                — clear short-term conversation
    GET  /docs, /openapi.json  — interactive docs & schema (no auth)

Auth is optional and off by default (single-machine use); set
AYAKA_HUB_API_KEYS="key1,key2" (or hub_api_keys in config) to require
it for external exposure.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time
from typing import List, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from ..config import Config
from ..core import AyakaCore
from ..events import ExpressionEvent, PerceptionEvent

log = logging.getLogger(__name__)


class ChatRequest(BaseModel):
    text: str = Field(min_length=1, max_length=8000, description="What the user says to Ayaka.")
    source: str = Field(default="api", max_length=64, description="Origin of the message.")


class RememberRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    kind: str = Field(default="episodic")


class SetFactRequest(BaseModel):
    key: str = Field(min_length=1, max_length=128)
    value: str = Field(min_length=1, max_length=2000)


def _parse_api_keys(raw: str) -> List[str]:
    return [k.strip() for k in raw.split(",") if k.strip()]


def create_app(config: Optional[Config] = None, core: Optional[AyakaCore] = None):
    config = config or Config()
    core = core or AyakaCore(config)
    app = FastAPI(
        title="Ayaka Core API",
        version="1.0.0",
        description=(
            "External API for the Kamisato Ayaka thinking core — "
            "chat, long-term memory, persona state. Take her anywhere."
        ),
    )
    app.add_middleware(
        CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"]
    )
    app.state.core = core
    app.state.config = config

    # --- optional API key auth -------------------------------------------
    api_keys = _parse_api_keys(getattr(config, "hub_api_keys", "") or "")
    app.state.api_keys = api_keys

    async def require_api_key(x_api_key: Optional[str] = Header(default=None)) -> str:
        """Dependency: valid API key when auth is enabled."""
        if not api_keys:
            return "anonymous"
        if x_api_key and any(secrets.compare_digest(x_api_key, k) for k in api_keys):
            return "client"
        raise HTTPException(status_code=401, detail="invalid or missing X-Api-Key")

    # --- lifecycle --------------------------------------------------------

    @app.on_event("startup")
    async def startup() -> None:
        await core.start()

    @app.on_event("shutdown")
    async def shutdown() -> None:
        await core.stop()

    # --- unauthenticated info ---------------------------------------------

    @app.get("/", tags=["info"])
    async def root() -> dict:
        return {
            "service": "ayaka-core",
            "version": "1.0.0",
            "character": "Kamisato Ayaka (神里綾華)",
            "endpoints": ["/health", "/chat", "/ws", "/memories", "/remember",
                          "/set_fact", "/consolidate", "/reset", "/docs"],
            "auth_required": bool(api_keys),
            "docs": "/docs",
        }

    # --- chat ---------------------------------------------------------------

    @app.post("/chat", dependencies=[Depends(require_api_key)], tags=["chat"])
    async def chat(req: ChatRequest) -> dict:
        event = PerceptionEvent(type="text", content=req.text, source=req.source)
        result = await core.perceive(event)
        return {
            "reply": result.content if result else "",
            "turn": result.turn if result else None,
            "ts": time.time(),
        }

    @app.post("/chat/stream", dependencies=[Depends(require_api_key)], tags=["chat"])
    async def chat_stream(req: ChatRequest):
        """Server-Sent Events: text_delta frames as tokens arrive, then the
        terminal events (text/speech/expression/done) — the low-latency
        external interface."""
        from fastapi.responses import StreamingResponse

        async def event_stream():
            queue: asyncio.Queue = asyncio.Queue()

            async def forward(ev: ExpressionEvent) -> None:
                await queue.put(ev)

            unsub = core.bus.subscribe(forward, event_type=ExpressionEvent)
            task = asyncio.create_task(core.perceive(
                PerceptionEvent(type="text", content=req.text, source=req.source)))
            try:
                while True:
                    ev = await asyncio.wait_for(queue.get(), timeout=120)
                    yield f"data: {json.dumps({'kind': ev.kind, 'turn': ev.turn, 'content': ev.content, 'metadata': ev.metadata}, ensure_ascii=False)}\n\n"
                    if ev.kind == "done":
                        break
            except asyncio.TimeoutError:
                yield 'data: {"kind": "error", "content": "timeout"}\n\n'
            finally:
                unsub()
                await task

        return StreamingResponse(event_stream(), media_type="text/event-stream")

    @app.websocket("/ws")
    async def ws_chat(ws: WebSocket) -> None:
        # optional auth: key passed as ?api_key= query param
        if api_keys:
            key = ws.query_params.get("api_key", "")
            if not any(secrets.compare_digest(key, k) for k in api_keys):
                await ws.close(code=4401, reason="invalid api key")
                return
        await ws.accept()
        unsubscribe = core.bus.subscribe(_ws_forwarder(ws), event_type=ExpressionEvent)
        try:
            while True:
                text = await ws.receive_text()
                if not text.strip():
                    await ws.send_json({"kind": "error", "content": "empty message"})
                    continue
                event = PerceptionEvent(type="text", content=text[:8000], source="websocket")
                try:
                    await core.perceive(event)
                except Exception:
                    log.exception("ws perceive failed")
                    await ws.send_json({"kind": "error", "content": "internal error"})
        except WebSocketDisconnect:
            pass
        finally:
            unsubscribe()

    def _ws_forwarder(ws: WebSocket):
        async def forward(event: ExpressionEvent) -> None:
            try:
                await ws.send_json({
                    "kind": event.kind,
                    "turn": event.turn,
                    "content": event.content,
                    "channel": event.channel,
                    "metadata": event.metadata,
                })
            except Exception:
                pass
        return forward

    # --- status & memory -----------------------------------------------------

    @app.get("/health", tags=["info"])
    async def health() -> dict:
        return {
            "provider": core.provider.name,
            "model": (
                core.config.online_model if core.provider.name == "online"
                else core.config.ollama_model
            ),
            "stm_turns": len(core.stm.turns),
            "ltm_memories": core.ltm.count(),
            "lore_chunks": core.rag.count(),
            "mood": core.persona.mood.to_dict(),
            "auth_required": bool(api_keys),
        }

    @app.get("/memories", tags=["memory"])
    async def memories(query: str = "", kind: str = "", top_k: int = Query(default=20, le=100),
                       _: str = Depends(require_api_key)) -> dict:
        if query:
            hits = core.ltm.recall(query, kind=kind or None, top_k=top_k)
        else:
            hits = []
        return {"facts": core.ltm.get_facts(), "memories": hits, "count": core.ltm.count()}

    @app.post("/remember", tags=["memory"])
    async def remember(req: RememberRequest, _: str = Depends(require_api_key)) -> dict:
        memory_id = core.ltm.remember(req.text, kind=req.kind)
        return {"stored": True, "id": memory_id}

    @app.post("/set_fact", tags=["memory"])
    async def set_fact(req: SetFactRequest, _: str = Depends(require_api_key)) -> dict:
        core.ltm.set_fact(req.key, req.value)
        return {"stored": True}

    @app.post("/consolidate", tags=["memory"])
    async def consolidate(_: str = Depends(require_api_key)) -> dict:
        stored = await core.consolidate()
        core.persist()
        return {"stored": stored}

    @app.post("/reset", tags=["session"])
    async def reset(_: str = Depends(require_api_key)) -> dict:
        core.stm.reset()
        return {"ok": True, "stm_turns": 0}

    return app


def run_hub(host: Optional[str] = None, port: Optional[int] = None) -> None:
    """Entry point: python -m ayaka.gateways.hub_api"""
    import uvicorn

    from ..config import load_config

    logging.basicConfig(level=logging.INFO)
    config = load_config()
    app = create_app(config)
    uvicorn.run(app, host=host or config.hub_host, port=port or config.hub_port)


if __name__ == "__main__":
    run_hub()
