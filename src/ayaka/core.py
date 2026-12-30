"""Ayaka Core: the orchestrator where every input is processed and every
output is dispatched to bodies.

Pipeline per perception:
  1. language detect -> STM add user turn
  2. build system prompt (soul + mood + lore RAG + LTM facts/memories)
  3. LLM chat with memory tools; execute tool calls in a loop
  4. STM add assistant turn; fold overflow into the working summary
  5. emit ExpressionEvents (text + speech + expression) on the bus

Session lifecycle:
  - persist(): STM + mood snapshot to disk (resume later)
  - consolidate(): "sleep" — distill the session into long-term memories
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import List, Optional

from .config import Config
from .event_bus import EventBus
from .events import ExpressionEvent, PerceptionEvent, new_id
from .memory import LongTermMemory, PersonaRAG, ShortTermMemory
from .persona import Mood, Persona, memory_tool_specs
from .reasoning import LLMProvider, LLMResponse, get_provider
from .tools import COMPUTER_TOOLS, GAME_TOOLS, run_computer_tool, run_game_tool

log = logging.getLogger(__name__)

MAX_TOOL_ROUNDS = 4


def detect_language(text: str) -> str:
    """Rough script-based language detection: ja / zh / en."""
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    kana = sum(1 for ch in text if "\u3040" <= ch <= "\u30ff")
    if kana > 0 and kana >= cjk / 4:
        return "ja"
    if cjk > 0:
        return "zh"
    return "en"


class AyakaCore:
    def __init__(self, config: Config, bus: Optional[EventBus] = None,
                 provider: Optional[LLMProvider] = None) -> None:
        self.config = config
        self.bus = bus or EventBus()
        self.provider = provider or get_provider(config)

        memory_dir = config.memory_dir
        memory_dir.mkdir(parents=True, exist_ok=True)
        self.stm = ShortTermMemory(window=config.stm_window)
        self.ltm = LongTermMemory(memory_dir / "ltm.sqlite", top_k=config.ltm_top_k)
        self.rag = PersonaRAG(Path(config.data_dir) / "lore", top_k=4)
        self.persona = Persona(self.rag, self.ltm)
        self._state_path = memory_dir / "session.json"

        self._restore()

    # ------------------------------------------------------------------
    # main loop
    # ------------------------------------------------------------------

    async def perceive(self, event: PerceptionEvent) -> Optional[ExpressionEvent]:
        """Process one perception end-to-end; emits expression events on
        the bus and returns the final text expression (if any).

        With config.streaming (default), text tokens stream to the bus as
        'text_delta' events as they arrive — bodies and clients render the
        reply incrementally instead of waiting for the full completion."""
        if getattr(self.config, "streaming", False):
            return await self._perceive_streaming(event)
        return await self._perceive_blocking(event)

    async def _perceive_blocking(self, event: PerceptionEvent) -> Optional[ExpressionEvent]:
        query = event.content

        self.stm.add("user", query, metadata={"source": event.source, "lang": detect_language(query)})

        system_prompt = self.persona.build_system_prompt(query)
        messages: List[dict] = [{"role": "system", "content": system_prompt}]
        messages.extend(self.stm.as_messages())

        tools = self._tool_specs()
        final_text = ""
        for _ in range(MAX_TOOL_ROUNDS):
            resp = await self.provider.chat(messages, tools=tools)
            if self.provider.last_error:
                await self._emit("text", "……抱歉，我一时思绪万千，请再对我说一次好吗？",
                                 channel=event.source, event=event)
                return None
            if not resp.tool_calls:
                final_text = resp.content
                break
            # tool-call round: append assistant tool_calls message, run tools
            messages.append(self._assistant_tool_message(resp))
            for call in resp.tool_calls:
                result = await self._execute_tool(call.name, call.arguments)
                messages.append({
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": json.dumps(result, ensure_ascii=False),
                })
        else:
            # exhausted tool rounds; force a plain answer
            messages.append({"role": "system", "content": "Please respond now without further tool calls."})
            resp = await self.provider.chat(messages, tools=None)
            final_text = resp.content or "……"

        if final_text:
            self.stm.add("assistant", final_text)
            self._maintain_summary(query)
            return await self._emit_response(final_text, event)
        return None

    async def _perceive_streaming(self, event: PerceptionEvent) -> Optional[ExpressionEvent]:
        from .reasoning.provider import LLMResponse, LLMStreamChunk

        query = event.content
        self.stm.add("user", query, metadata={"source": event.source, "lang": detect_language(query)})

        system_prompt = self.persona.build_system_prompt(query)
        messages: List[dict] = [{"role": "system", "content": system_prompt}]
        messages.extend(self.stm.as_messages())
        tools = self._tool_specs()
        # turn id created up-front so streaming deltas carry it too
        turn = new_id("turn")

        final_text = ""
        emitted_deltas = 0
        for _ in range(MAX_TOOL_ROUNDS):
            got_text = False
            async for chunk in self.provider.chat_stream(messages, tools=tools):
                if isinstance(chunk, LLMResponse):
                    resp = chunk
                    if self.provider.last_error:
                        await self._emit("text", "……抱歉，我一时思绪万千，请再对我说一次好吗？",
                                         channel=event.source, event=event)
                        return None
                    break
                if chunk.text and not chunk.tool_call:
                    got_text = True
                    final_text += chunk.text
                    emitted_deltas += 1
                    await self._emit("text_delta", chunk.text, channel=event.source,
                                     event=event, turn=turn)
            else:
                resp = None
            if resp is None and not got_text:
                # provider yielded nothing usable
                if self.provider.last_error:
                    await self._emit("text", "……抱歉，我一时思绪万千，请再对我说一次好吗？",
                                     channel=event.source, event=event)
                    return None
                break
            if resp is not None and resp.tool_calls:
                # tool-call round: no streamed text expected; execute tools
                messages.append(self._assistant_tool_message(resp))
                for call in resp.tool_calls:
                    result = await self._execute_tool(call.name, call.arguments)
                    messages.append({
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": json.dumps(result, ensure_ascii=False),
                    })
                continue
            # plain streamed answer
            break
        else:
            # exhausted tool rounds; force a plain answer (blocking is fine)
            messages.append({"role": "system", "content": "Please respond now without further tool calls."})
            resp = await self.provider.chat(messages, tools=None)
            final_text = resp.content or "……"

        if not final_text:
            return None
        if not emitted_deltas:
            # nothing streamed (e.g. fallback path) — emit the whole text
            await self._emit("text_delta", final_text, channel=event.source,
                             event=event, turn=turn)
        self.stm.add("assistant", final_text)
        self._maintain_summary(query)
        return await self._emit_response(final_text, event, turn=turn)

    # ------------------------------------------------------------------
    # tool execution: memory tools (sync) + game/computer tools (async).
    # This is the core-as-tool-user direction: Ayaka calls external
    # tools as part of thinking.
    # ------------------------------------------------------------------

    async def _execute_tool(self, name: str, args: dict) -> dict:
        if name.startswith("game."):
            return await run_game_tool(name, args)
        if name.startswith("computer."):
            return await run_computer_tool(name, args)
        return self._execute_memory_tool(name, args)

    def _tool_specs(self) -> List[dict]:
        """OpenAI-style tool specs: memory tools + game + computer use."""
        specs = memory_tool_specs()
        if self.config.enable_game_tools:
            for t in GAME_TOOLS:
                specs.append({
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t["description"],
                        "parameters": t["parameters"],
                    },
                })
        if self.config.enable_computer_tools:
            for t in COMPUTER_TOOLS:
                specs.append({
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t["description"],
                        "parameters": t["parameters"],
                    },
                })
        return specs

    def _execute_memory_tool(self, name: str, args: dict) -> dict:
        try:
            if name == "remember":
                self.ltm.remember(args["text"], kind=args.get("kind", "episodic"))
                return {"ok": True, "stored": True}
            if name == "recall_memories":
                hits = self.ltm.recall(args["query"])
                return {"ok": True, "memories": [h["text"] for h in hits]}
            if name == "set_fact":
                self.ltm.set_fact(args["key"], args["value"])
                return {"ok": True, "stored": True}
            return {"ok": False, "error": f"unknown tool {name}"}
        except Exception as exc:
            log.exception("memory tool %s failed", name)
            return {"ok": False, "error": str(exc)}

    @staticmethod
    def _assistant_tool_message(resp: LLMResponse) -> dict:
        # Prefer provider-native tool_call objects (e.g. Gemini's
        # thought_signature must round-trip verbatim); fall back to the
        # normalized OpenAI-style shape.
        native = None
        raw_msg = getattr(getattr(resp, "raw", None), "choices", None)
        if raw_msg:
            try:
                native = raw_msg[0].message.model_dump(exclude_none=True)
            except Exception:
                native = None
        if native is not None and native.get("tool_calls"):
            msg = {"role": "assistant"}
            if native.get("content"):
                msg["content"] = native["content"]
            msg["tool_calls"] = native["tool_calls"]
            return msg
        return {
            "role": "assistant",
            "content": resp.content or "",
            "tool_calls": [
                tc.raw if tc.raw is not None else {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.name, "arguments": json.dumps(tc.arguments, ensure_ascii=False)},
                }
                for tc in resp.tool_calls
            ],
        }

    # ------------------------------------------------------------------
    # expression
    # ------------------------------------------------------------------

    async def _emit_response(self, text: str, perception: PerceptionEvent,
                             turn: Optional[str] = None) -> ExpressionEvent:
        # one turn id groups every event of this response: external
        # clients use it to correlate text/speech/expression/done
        turn = turn or new_id("turn")
        primary = await self._emit("text", text, channel=perception.source,
                                   event=perception, turn=turn)
        # bodies subscribe to these and render as available
        speech = await self._emit("speech", text, channel=perception.source,
                                  event=perception, turn=turn)
        speech.metadata["lang"] = detect_language(text)
        mood = self.persona.mood.to_dict()
        expression = await self._emit(
            "expression", {"derived_from": text, "mood": mood},
            channel=perception.source, event=perception, turn=turn,
        )
        # bodies (avatar, vtuber) read the mood from metadata
        expression.metadata["mood"] = mood
        primary.turn = turn
        # signals streaming clients that this response is complete
        await self._emit("done", turn, channel=perception.source,
                         event=perception, turn=turn)
        return primary

    async def _emit(self, kind: str, content, channel: str = "default",
                    event: Optional[PerceptionEvent] = None,
                    turn: Optional[str] = None) -> ExpressionEvent:
        exp = ExpressionEvent(
            kind=kind, content=content, channel=channel, turn=turn,
            metadata={"perception_id": event.id} if event else {},
        )
        await self.bus.publish(exp)
        return exp

    # ------------------------------------------------------------------
    # summary maintenance (STM rolling summary)
    # ------------------------------------------------------------------

    def _maintain_summary(self, query: str) -> None:
        if not self.stm.needs_summary():
            return
        fold_text = self.stm.summarize_request()
        if fold_text is None:
            return
        # fold synchronously with a prompt-style compression via provider
        import asyncio

        task = asyncio.ensure_future(self._summarize(fold_text))
        task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)

    async def _summarize(self, fold_text: str) -> None:
        prompt = (
            "Summarize the following conversation between the User and Ayaka into a "
            "compact third-person summary (max 150 words). Preserve names, commitments, "
            "emotional beats, and open threads:\n\n" + fold_text
        )
        resp = await self.provider.chat([{"role": "system", "content": "You are a summarization assistant."},
                                         {"role": "user", "content": prompt}])
        if resp.content and not self.provider.last_error:
            self.stm.apply_summary(resp.content)

    # ------------------------------------------------------------------
    # session persistence + consolidation ("sleep")
    # ------------------------------------------------------------------

    def persist(self) -> None:
        data = {
            "stm": self.stm.to_dict(),
            "mood": self.persona.mood.to_dict(),
        }
        self._state_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def _restore(self) -> None:
        if not self._state_path.exists():
            return
        try:
            data = json.loads(self._state_path.read_text(encoding="utf-8"))
            self.stm = ShortTermMemory.from_dict(data.get("stm", {}))
            self.persona.mood = Mood.from_dict(data.get("mood", {}))
        except Exception:
            log.exception("failed to restore session state")

    async def consolidate(self) -> List[str]:
        """Session-end 'sleep': distill STM into long-term memories."""
        transcript = "\n".join(
            f"{'User' if t.role == 'user' else 'Ayaka'}: {t.content}"
            for t in self.stm.turns
        )
        if not transcript.strip():
            return []
        prompt = (
            "Extract lasting memories from this conversation between the User and Ayaka. "
            "Return a JSON array of objects {\"text\": ..., \"kind\": episodic|semantic|relationship}. "
            "Only include things worth remembering long-term (facts about the user, shared "
            "moments, promises, preferences). Max 6 items. Conversation:\n\n" + transcript
        )
        stored: List[str] = []
        try:
            resp = await self.provider.chat([
                {"role": "system", "content": "You extract structured memories. Output only JSON."},
                {"role": "user", "content": prompt},
            ])
            if resp.content and not self.provider.last_error:
                text = resp.content.strip()
                if text.startswith("```"):
                    text = text.strip("`").removeprefix("json").strip()
                items = json.loads(text)
                for item in items:
                    if isinstance(item, dict) and item.get("text"):
                        self.ltm.remember(item["text"], kind=item.get("kind", "episodic"))
                        stored.append(item["text"])
        except Exception:
            log.exception("consolidation failed")
        return stored

    # ------------------------------------------------------------------

    async def start(self) -> None:
        await self.bus.start()
        if self.provider.name == "ollama":
            # preload the model so the first user message isn't cold
            asyncio.get_event_loop().create_task(self._warm_ollama())

    async def _warm_ollama(self) -> None:
        try:
            import ollama

            await ollama.AsyncClient(host=self.config.ollama_host).chat(
                model=self.config.ollama_model,
                keep_alive=self.config.ollama_keep_alive,
                messages=[{"role": "user", "content": "warm"}],
                options={"num_predict": 1},
            )
            log.info("ollama model %s preloaded (resident %s)",
                     self.config.ollama_model, self.config.ollama_keep_alive)
        except Exception:
            log.debug("ollama warm-up skipped", exc_info=True)

    async def stop(self) -> None:
        await self.consolidate()
        self.persist()
        self.ltm.close()
        await self.bus.stop()
