"""FastAPI hub gateway (repo roadmap Phase 2): REST + WebSocket.

- POST /chat          — one-shot perception, returns Ayaka's text reply
- WS  /ws             — streaming chat; every expression event (text,
                        speech, expression) is pushed as JSON
- GET  /health        — provider + memory status
- GET  /memories      — inspect long-term memory
- POST /consolidate   — trigger the session "sleep" consolidation

This is the primary real-time channel external tools (MCP, vtuber,
games) connect to when they are not MCP-native.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

from fastapi import FastAPI, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from ..config import Config
from ..core import AyakaCore
from ..events import ExpressionEvent, PerceptionEvent

log = logging.getLogger(__name__)


class ChatRequest(BaseModel):
    text: str
    source: str = "api"


def create_app(config: Optional[Config] = None, core: Optional[AyakaCore] = None):
    from fastapi import WebSocketDisconnect

    config = config or Config()
    core = core or AyakaCore(config)
    app = FastAPI(title="Ayaka Core Hub", version="0.2.0")
    app.add_middleware(
        CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"]
    )
    app.state.core = core
    app.state.config = config

    @app.on_event("startup")
    async def startup() -> None:
        await core.start()

    @app.on_event("shutdown")
    async def shutdown() -> None:
        await core.stop()

    @app.post("/chat")
    async def chat(req: ChatRequest) -> dict:
        event = PerceptionEvent(type="text", content=req.text, source=req.source)
        result = await core.perceive(event)
        return {"reply": result.content if result else "", "turn": result.turn if result else None}

    @app.websocket("/ws")
    async def ws_chat(ws: WebSocket) -> None:
        await ws.accept()
        unsubscribe = core.bus.subscribe(
            _ws_forwarder(ws), event_type=ExpressionEvent
        )
        try:
            while True:
                text = await ws.receive_text()
                if not text.strip():
                    continue
                event = PerceptionEvent(type="text", content=text, source="websocket")
                await core.perceive(event)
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

    @app.get("/health")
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
        }

    @app.get("/memories")
    async def memories(query: str = "", kind: str = "", top_k: int = 20) -> dict:
        if query:
            hits = core.ltm.recall(query, kind=kind or None, top_k=top_k)
        else:
            hits = []
        return {"facts": core.ltm.get_facts(), "memories": hits, "count": core.ltm.count()}

    @app.post("/consolidate")
    async def consolidate() -> dict:
        stored = await core.consolidate()
        core.persist()
        return {"stored": stored}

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
