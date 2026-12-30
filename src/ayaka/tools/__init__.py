"""External tool layer: bodies exposed as callable tools for the core.

This is the 'core-as-tool-user' direction: Ayaka's reasoning loop can
invoke these while thinking, e.g. play music, check a game state, or
act on the desktop. They are also exposed through the MCP server so
external clients share the same capabilities.
"""

from .game_tools import GAME_TOOLS, run_game_tool
from .computer_tools import COMPUTER_TOOLS, run_computer_tool

__all__ = ["GAME_TOOLS", "run_game_tool", "COMPUTER_TOOLS", "run_computer_tool"]
