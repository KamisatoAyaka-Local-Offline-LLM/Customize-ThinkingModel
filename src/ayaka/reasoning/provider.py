"""LLMProvider: one interface over online (OpenAI-compatible) and
local (Ollama) backends. Switching is a config flip (confirmed decision 1).
"""

from __future__ import annotations

import json
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from ..config import Config

log = logging.getLogger(__name__)


@dataclass
class ToolCall:
    """Normalized tool call, identical shape regardless of backend."""

    id: str
    name: str
    arguments: Dict[str, Any] = field(default_factory=dict)
    raw: Optional[Dict[str, Any]] = None  # provider-native tool_call object


@dataclass
class LLMResponse:
    content: str = ""
    tool_calls: List[ToolCall] = field(default_factory=list)
    raw: Any = None


ToolSpec = Dict[str, Any]


class LLMProvider(ABC):
    """Abstract chat backend with tool-calling support."""

    name: str = "abstract"

    def __init__(self, config: Config) -> None:
        self.config = config

    @abstractmethod
    async def chat(
        self,
        messages: List[Dict[str, str]],
        tools: Optional[List[ToolSpec]] = None,
    ) -> LLMResponse:
        """Send a chat completion request. Must not raise on ordinary
        API errors — returns LLMResponse with empty content and sets
        `last_error` so callers can degrade gracefully."""

    @property
    def last_error(self) -> Optional[str]:
        return getattr(self, "_last_error", None)


class OnlineProvider(LLMProvider):
    """OpenAI-compatible HTTP backend (e.g. GLM, OpenAI, DeepSeek, vLLM)."""

    name = "online"

    def __init__(self, config: Config) -> None:
        super().__init__(config)
        if not config.online_api_key:
            log.warning("online provider selected but no API key configured")
        self._client = None

    async def _get_client(self):
        if self._client is None:
            from openai import AsyncOpenAI

            self._client = AsyncOpenAI(
                base_url=self.config.online_base_url,
                api_key=self.config.online_api_key or "EMPTY",
            )
        return self._client

    async def chat(self, messages, tools=None):
        self._last_error = None
        try:
            client = await self._get_client()
            kwargs: Dict[str, Any] = {
                "model": self.config.online_model,
                "messages": messages,
            }
            if tools:
                kwargs["tools"] = tools
                kwargs["tool_choice"] = "auto"
            resp = await client.chat.completions.create(**kwargs)
            choice = resp.choices[0].message
            tool_calls = []
            for tc in (choice.tool_calls or []):
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {"_raw": tc.function.arguments}
                tool_calls.append(ToolCall(
                    id=tc.id, name=tc.function.name, arguments=args,
                    raw=tc.model_dump() if hasattr(tc, "model_dump") else dict(tc),
                ))
            return LLMResponse(content=choice.content or "", tool_calls=tool_calls, raw=resp)
        except Exception as exc:  # network / auth / rate limit
            self._last_error = f"{type(exc).__name__}: {exc}"
            log.error("online provider error: %s", self._last_error)
            return LLMResponse()


class OllamaProvider(LLMProvider):
    """Local Ollama backend (qwen2.5)."""

    name = "ollama"

    async def chat(self, messages, tools=None):
        self._last_error = None
        try:
            import ollama

            client = ollama.AsyncClient(host=self.config.ollama_host)
            kwargs: Dict[str, Any] = {
                "model": self.config.ollama_model,
                "messages": messages,
            }
            if tools:
                kwargs["tools"] = tools
            resp = await client.chat(**kwargs)
            msg = resp["message"]
            tool_calls = []
            for tc in msg.get("tool_calls") or []:
                fn = tc.get("function", {})
                args = fn.get("arguments", {})
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except json.JSONDecodeError:
                        args = {"_raw": args}
                tool_calls.append(ToolCall(id=tc.get("id", ""), name=fn.get("name", ""), arguments=args))
            return LLMResponse(content=msg.get("content") or "", tool_calls=tool_calls, raw=resp)
        except Exception as exc:
            self._last_error = f"{type(exc).__name__}: {exc}"
            log.error("ollama provider error: %s", self._last_error)
            return LLMResponse()


class MockProvider(LLMProvider):
    """Deterministic provider for tests. Echoes a canned reply and
    can simulate tool calls."""

    name = "mock"

    def __init__(self, config: Config, replies: Optional[List[LLMResponse]] = None,
                 script: Optional[Callable[[List[dict]], LLMResponse]] = None) -> None:
        super().__init__(config)
        self.replies = replies or []
        self.script = script
        self.calls: List[List[dict]] = []

    async def chat(self, messages, tools=None):
        self.calls.append(list(messages))
        if self.script:
            return self.script(messages)
        if self.replies:
            reply = self.replies.pop(0)
        else:
            reply = LLMResponse(content="(mock reply)")
        return reply


def get_provider(config: Config) -> LLMProvider:
    """Factory: build the provider selected by config.provider."""
    if config.provider == "online":
        return OnlineProvider(config)
    if config.provider == "ollama":
        return OllamaProvider(config)
    if config.provider == "mock":
        return MockProvider(config)
    raise ValueError(f"unknown provider: {config.provider!r} (use 'online', 'ollama', or 'mock')")
