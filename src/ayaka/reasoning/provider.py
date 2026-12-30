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


class LLMStreamChunk:
    """One streamed chunk: either a text delta or a (partial) tool call."""

    __slots__ = ("text", "tool_call")

    def __init__(self, text: str = "", tool_call: Optional["ToolCall"] = None) -> None:
        self.text = text
        self.tool_call = tool_call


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

    async def chat_stream(self, messages, tools=None):
        """Token-level streaming variant. Yields LLMStreamChunk with
        .text deltas; tool calls arrive only when fully assembled
        (chunk.tool_call set, .text empty). The final chunk is an
        LLMResponse (has .content/.tool_calls) so callers get the
        complete result. Default implementation degrades to a single
        non-streamed chunk — providers override for real streaming."""
        resp = await self.chat(messages, tools=tools)
        if resp.content:
            yield LLMStreamChunk(text=resp.content)
        yield resp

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

    async def chat_stream(self, messages, tools=None):
        """Stream text deltas as they arrive; tool calls are assembled
        from argument deltas and yielded complete. Final yield is the
        full LLMResponse."""
        self._last_error = None
        try:
            client = await self._get_client()
            kwargs: Dict[str, Any] = {
                "model": self.config.online_model,
                "messages": messages,
                "stream": True,
            }
            if tools:
                kwargs["tools"] = tools
                kwargs["tool_choice"] = "auto"
            stream = await client.chat.completions.create(**kwargs)
        except Exception as exc:
            self._last_error = f"{type(exc).__name__}: {exc}"
            log.error("online provider stream error: %s", self._last_error)
            yield LLMResponse()
            return

        content_parts: List[str] = []
        # tool call assembly: index -> {id, name, arguments}
        pending_calls: Dict[int, dict] = {}
        pending_complete: List[dict] = []  # whole calls as Gemini streams them
        native_message: Optional[dict] = None
        finish_reason = None

        try:
            async for chunk in stream:
                if not chunk.choices:
                    continue
                choice = chunk.choices[0]
                finish_reason = choice.finish_reason or finish_reason
                delta = choice.delta
                if delta is None:
                    continue
                if delta.content:
                    content_parts.append(delta.content)
                    yield LLMStreamChunk(text=delta.content)
                for tc in (delta.tool_calls or []):
                    fn_args = (tc.function.arguments or "") if tc.function else ""
                    fn_name = (tc.function.name or "") if tc.function else ""
                    # Gemini-style: each delta carries a complete tool call
                    # (index=None, own id, full JSON arguments). OpenAI-style
                    # fragments (index set, partial arguments) accumulate.
                    complete = (
                        tc.index is None and tc.id and fn_args
                        and fn_args.rstrip().endswith("}")
                    )
                    if complete:
                        entry = {"id": tc.id, "name": fn_name,
                                 "arguments": fn_args, "extra": {},
                                 "complete": True}
                        try:
                            dumped = tc.model_dump(exclude_none=True)
                            if dumped.get("extra_content"):
                                entry["extra"] = dumped["extra_content"]
                        except Exception:
                            pass
                        pending_complete.append(entry)
                        continue
                    entry = pending_calls.setdefault(
                        tc.index, {"id": "", "name": "", "arguments": "", "extra": {}})
                    if tc.id:
                        entry["id"] = tc.id
                    if fn_name:
                        entry["name"] += fn_name
                    if fn_args:
                        entry["arguments"] += fn_args
                    # preserve provider extras (Gemini's thought_signature
                    # must round-trip verbatim or the next round 400s)
                    try:
                        dumped = tc.model_dump(exclude_none=True)
                        if dumped.get("extra_content"):
                            entry["extra"] = dumped["extra_content"]
                    except Exception:
                        pass
        except Exception as exc:
            self._last_error = f"{type(exc).__name__}: {exc}"
            log.error("online stream interrupted: %s", self._last_error)
            yield LLMResponse()
            return

        # assemble the final response: complete calls first (Gemini),
        # then accumulated fragments (OpenAI-style). Signatures must stay
        # under the extra_content.google wrapper — inlining them 400s.
        tool_calls: List[ToolCall] = []
        native_calls: List[dict] = []
        for entry in pending_complete:
            try:
                args = json.loads(entry["arguments"] or "{}")
            except json.JSONDecodeError:
                args = {"_raw": entry["arguments"]}
            tool_calls.append(ToolCall(id=entry["id"], name=entry["name"], arguments=args))
            native = {"id": entry["id"], "type": "function",
                      "function": {"name": entry["name"], "arguments": entry["arguments"]}}
            if entry.get("extra"):
                native["extra_content"] = entry["extra"]
            native_calls.append(native)
        for idx in sorted(pending_calls):
            entry = pending_calls[idx]
            try:
                args = json.loads(entry["arguments"] or "{}")
            except json.JSONDecodeError:
                args = {"_raw": entry["arguments"]}
            tool_calls.append(ToolCall(id=entry["id"], name=entry["name"], arguments=args))
            native = {"id": entry["id"], "type": "function",
                      "function": {"name": entry["name"], "arguments": entry["arguments"]}}
            if entry.get("extra"):
                native["extra_content"] = entry["extra"]
            native_calls.append(native)
        resp = LLMResponse(content="".join(content_parts), tool_calls=tool_calls, raw=None)
        if native_calls:
            # native-style message shim so thought-signature round-trips
            # work for streamed tool calls too
            resp.raw = _StreamedRawMessage(content=resp.content, tool_calls=native_calls,
                                           finish_reason=finish_reason)
        yield resp


class _StreamedRawMessage:
    """Minimal raw-message shim so core._assistant_tool_message can build
    native-style assistant messages from streamed tool calls."""

    def __init__(self, content: str, tool_calls: List[dict], finish_reason: Optional[str]) -> None:
        # mimic openai response structure: raw.choices[0].message
        self.choices = [_StreamedChoice(_StreamedMessage(content, tool_calls))]
        self.finish_reason = finish_reason


class _StreamedChoice:
    def __init__(self, message) -> None:
        self.message = message


class _StreamedMessage:
    def __init__(self, content: str, tool_calls: List[dict]) -> None:
        self.content = content
        self.tool_calls = tool_calls

    def model_dump(self, exclude_none: bool = True) -> dict:
        d = {"role": "assistant"}
        if self.content:
            d["content"] = self.content
        if self.tool_calls:
            d["tool_calls"] = self.tool_calls
        return d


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
                # keep the model resident: kills multi-second cold-load latency
                "keep_alive": self.config.ollama_keep_alive,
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

    async def chat_stream(self, messages, tools=None):
        """Ollama token streaming with keep-alive; tool calls yield whole."""
        self._last_error = None
        try:
            import ollama

            client = ollama.AsyncClient(host=self.config.ollama_host)
            kwargs: Dict[str, Any] = {
                "model": self.config.ollama_model,
                "messages": messages,
                "stream": True,
                "keep_alive": self.config.ollama_keep_alive,
            }
            if tools:
                kwargs["tools"] = tools
            stream = await client.chat(**kwargs)
        except Exception as exc:
            self._last_error = f"{type(exc).__name__}: {exc}"
            log.error("ollama provider stream error: %s", self._last_error)
            yield LLMResponse()
            return

        content_parts: List[str] = []
        tool_calls: List[ToolCall] = []
        try:
            async for chunk in stream:
                msg = chunk.get("message", {})
                text = msg.get("content") or ""
                if text:
                    content_parts.append(text)
                    yield LLMStreamChunk(text=text)
                for tc in msg.get("tool_calls") or []:
                    fn = tc.get("function", {})
                    args = fn.get("arguments", {})
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except json.JSONDecodeError:
                            args = {"_raw": args}
                    tool_calls.append(ToolCall(id=tc.get("id", ""), name=fn.get("name", ""), arguments=args))
        except Exception as exc:
            self._last_error = f"{type(exc).__name__}: {exc}"
            log.error("ollama stream interrupted: %s", self._last_error)
            yield LLMResponse()
            return
        yield LLMResponse(content="".join(content_parts), tool_calls=tool_calls)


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
