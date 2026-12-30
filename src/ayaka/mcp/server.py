"""MCP server: exposes the Ayaka core as MCP tools.

Tools:
  ayaka.chat          — send a message, get Ayaka's reply (text in, text out)
  ayaka.remember      — store a long-term memory
  ayaka.recall        — search long-term memories
  ayaka.set_fact      — store/update a stable fact about the user
  ayaka.health        — provider/memory/mood status
  ayaka.consolidate   — trigger the session "sleep" (STM -> LTM)

Run standalone:  python -m ayaka.mcp.server
(The FastAPI hub stays the real-time channel; MCP is the tool ecosystem.)
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Optional

from ..config import Config, load_config
from ..core import AyakaCore
from ..events import PerceptionEvent

log = logging.getLogger(__name__)

CHAT_TOOL_DESCRIPTION = (
    "Talk to Kamisato Ayaka. She is an in-character AI companion with "
    "long-term memory; send a user message and receive her reply. "
    "Matches the user's language (Chinese/Japanese/English)."
)


def create_mcp_server(core: Optional[AyakaCore] = None,
                      config: Optional[Config] = None):
    """Build an MCP Server wired to an Ayaka core (or create one)."""
    from mcp.server.mcpserver import MCPServer

    config = config or (core.config if core else load_config())
    core = core or AyakaCore(config)

    server = MCPServer(
        name="ayaka-core",
        title="Ayaka Core",
        description="Kamisato Ayaka thinking core: chat, memory, persona.",
    )

    @server.tool(name="ayaka.chat", description=CHAT_TOOL_DESCRIPTION)
    async def chat(message: str, source: str = "mcp") -> str:
        """Send a user message to Ayaka and get her reply."""
        event = PerceptionEvent(type="text", content=message, source=source)
        result = await core.perceive(event)
        return result.content if result else ""

    @server.tool(name="ayaka.remember",
                 description="Store a long-term memory for Ayaka (episodic/semantic/relationship).")
    async def remember(text: str, kind: str = "episodic") -> str:
        """Store a memory in Ayaka's long-term memory."""
        memory_id = core.ltm.remember(text, kind=kind)
        return json.dumps({"stored": True, "id": memory_id})

    @server.tool(name="ayaka.recall",
                 description="Search Ayaka's long-term memories about the user and shared past.")
    async def recall(query: str, top_k: int = 5) -> str:
        """Search long-term memories by semantic similarity."""
        hits = core.ltm.recall(query, top_k=top_k)
        return json.dumps({"memories": [
            {"text": h["text"], "kind": h["kind"], "similarity": h["similarity"]} for h in hits
        ]}, ensure_ascii=False)

    @server.tool(name="ayaka.set_fact",
                 description="Store or update a stable fact about the user (key-value).")
    async def set_fact(key: str, value: str) -> str:
        """Store or update a stable user fact."""
        core.ltm.set_fact(key, value)
        return json.dumps({"stored": True})

    @server.tool(name="ayaka.health",
                 description="Ayaka core status: provider, model, memory sizes, mood.")
    async def health() -> str:
        """Report core status."""
        return json.dumps({
            "provider": core.provider.name,
            "model": (core.config.online_model if core.provider.name == "online"
                      else core.config.ollama_model),
            "stm_turns": len(core.stm.turns),
            "ltm_memories": core.ltm.count(),
            "lore_chunks": core.rag.count(),
            "mood": core.persona.mood.to_dict(),
        }, ensure_ascii=False)

    @server.tool(name="ayaka.consolidate",
                 description="Trigger session consolidation ('sleep'): distill the conversation into long-term memories.")
    async def consolidate() -> str:
        """Run session consolidation now."""
        stored = await core.consolidate()
        core.persist()
        return json.dumps({"stored": stored}, ensure_ascii=False)

    # keep a reference so callers/tests can reach the core
    server.state = core  # type: ignore[attr-defined]
    return server


async def run_mcp_server_async(core: Optional[AyakaCore] = None,
                               config: Optional[Config] = None) -> None:
    server = create_mcp_server(core, config)
    core = server.state
    await core.start()
    try:
        await server.run_stdio_async()
    finally:
        await core.stop()


def run_mcp_server() -> None:
    """Entry point: python -m ayaka.mcp.server"""
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run_mcp_server_async())


if __name__ == "__main__":
    run_mcp_server()
