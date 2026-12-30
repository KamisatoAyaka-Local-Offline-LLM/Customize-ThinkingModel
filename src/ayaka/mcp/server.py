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

    # --- gaming / computer-use capabilities, shared with the reasoning loop ---
    # (typed signatures; MCPServer derives schemas from them via pydantic)

    from ..tools import run_computer_tool, run_game_tool

    async def _json_result(coro) -> str:
        result = await coro
        return json.dumps(result, ensure_ascii=False)

    @server.tool(name="game.status",
                 description="List windows that look like running games (titles + process ids).")
    async def game_status() -> str:
        """List running game-like windows."""
        return await _json_result(run_game_tool("game.status", {}))

    @server.tool(name="game.press",
                 description="Press a key or chord (e.g. 'w', 'space', 'ctrl+d') in a game window.")
    async def game_press(keys: str, window: str = "", repeat: int = 1) -> str:
        """Press keys in a game window."""
        return await _json_result(run_game_tool("game.press", {
            "keys": keys, "window": window or None, "repeat": repeat}))

    @server.tool(name="game.click",
                 description="Click at a position inside a game window.")
    async def game_click(x: int, y: int, button: str = "left", window: str = "") -> str:
        """Click inside a game window."""
        return await _json_result(run_game_tool("game.click", {
            "x": x, "y": y, "button": button, "window": window or None}))

    @server.tool(name="game.screenshot",
                 description="Capture a game window screenshot for vision input.")
    async def game_screenshot(window: str = "") -> str:
        """Screenshot a game window."""
        return await _json_result(run_game_tool("game.screenshot", {"window": window or None}))

    @server.tool(name="computer.status",
                 description="List open application windows (title + pid).")
    async def computer_status() -> str:
        """List open application windows."""
        return await _json_result(run_computer_tool("computer.status", {}))

    @server.tool(name="computer.app",
                 description="Launch or focus an application, e.g. 'notepad', 'chrome'.")
    async def computer_app(name: str) -> str:
        """Launch or focus an application."""
        return await _json_result(run_computer_tool("computer.app", {"name": name}))

    @server.tool(name="computer.type",
                 description="Type text into the currently focused window.")
    async def computer_type(text: str) -> str:
        """Type text into the focused window."""
        return await _json_result(run_computer_tool("computer.type", {"text": text}))

    @server.tool(name="computer.key",
                 description="Press a key or chord, e.g. 'enter', 'ctrl+v', 'win'.")
    async def computer_key(keys: str) -> str:
        """Press a key or chord."""
        return await _json_result(run_computer_tool("computer.key", {"keys": keys}))

    @server.tool(name="computer.click",
                 description="Click an absolute screen position.")
    async def computer_click(x: int, y: int, button: str = "left") -> str:
        """Click an absolute screen position."""
        return await _json_result(run_computer_tool("computer.click", {
            "x": x, "y": y, "button": button}))

    @server.tool(name="computer.clipboard",
                 description="Read or write the clipboard.")
    async def computer_clipboard(action: str, text: str = "") -> str:
        """Read ('read') or write ('write') the clipboard."""
        args = {"action": action}
        if text:
            args["text"] = text
        return await _json_result(run_computer_tool("computer.clipboard", args))

    @server.tool(name="computer.screenshot",
                 description="Capture the screen for vision input.")
    async def computer_screenshot() -> str:
        """Screenshot the screen."""
        return await _json_result(run_computer_tool("computer.screenshot", {}))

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
