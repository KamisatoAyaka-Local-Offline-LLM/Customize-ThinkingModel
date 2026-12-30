"""Event types flowing through the Ayaka Core event bus.

Two directions:
- PerceptionEvent: input flowing INTO the core (text, voice transcript,
  game events, tool results, system events).
- ExpressionEvent: output flowing OUT of the core to bodies (text, speech,
  facial expression, video, actions).
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, Optional


def _now() -> float:
    return time.time()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


@dataclass
class PerceptionEvent:
    """Anything the core perceives. Normalized input format."""

    type: str                # text | voice_transcript | vision | game_event | system | tool_result
    content: str             # normalized text content of the perception
    source: str = "unknown"  # terminal | mic | websocket | mcp:<name> | ...
    metadata: Dict[str, Any] = field(default_factory=dict)
    id: str = field(default_factory=lambda: new_id("evt"))
    timestamp: float = field(default_factory=_now)


@dataclass
class ExpressionEvent:
    """An act of self-expression emitted by the core, rendered by bodies.

    A single `turn` groups events that belong together (e.g., speech +
    facial expression + subtitle all share a turn id).
    """

    kind: str                # speech | text | expression | action | video | state
    content: Any             # payload: str for text/speech, dict otherwise
    turn: Optional[str] = None      # groups events of one response turn
    channel: str = "default" # routing hint for bodies
    metadata: Dict[str, Any] = field(default_factory=dict)
    id: str = field(default_factory=lambda: new_id("exp"))
    timestamp: float = field(default_factory=_now)


@dataclass
class TurnState:
    """Mutable state carried while the core processes one turn."""

    perception: PerceptionEvent
    turn_id: str = field(default_factory=lambda: new_id("turn"))
    tool_calls: list = field(default_factory=list)
    started: float = field(default_factory=_now)
