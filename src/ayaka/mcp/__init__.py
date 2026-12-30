"""MCP layer: the Ayaka core as an MCP server (Phase 3).

External MCP-capable clients (editors, desktop agents, games, custom
tools) drive Ayaka through standard MCP tools instead of bespoke APIs.
"""

from .server import create_mcp_server, run_mcp_server

__all__ = ["create_mcp_server", "run_mcp_server"]
