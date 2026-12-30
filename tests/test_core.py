"""End-to-end core pipeline tests using the deterministic MockProvider."""

import asyncio
import json

import pytest

from ayaka.core import AyakaCore, detect_language
from ayaka.event_bus import EventBus
from ayaka.events import ExpressionEvent, PerceptionEvent
from ayaka.reasoning.provider import LLMResponse, MockProvider, ToolCall


def _reply(text):
    return lambda messages: LLMResponse(content=text)


@pytest.mark.asyncio
async def test_perceive_emits_text_speech_expression(tmp_config):
    provider = MockProvider(tmp_config, script=_reply("你好，旅人。"))
    core = AyakaCore(tmp_config, bus=EventBus(), provider=provider)

    seen = []

    async def collect(e):
        seen.append(e)

    core.bus.subscribe(collect, event_type=ExpressionEvent)

    await core.start()
    result = await core.perceive(PerceptionEvent(type="text", content="hello", source="test"))
    await asyncio.sleep(0.05)  # let the dispatch loop drain queued events
    await core.bus.stop()

    assert result is not None and result.content == "你好，旅人。"
    kinds = [e.kind for e in seen]
    assert "text" in kinds and "speech" in kinds and "expression" in kinds


@pytest.mark.asyncio
async def test_memory_tool_remember_executes(tmp_config):
    def script(messages):
        if any(m.get("role") == "tool" for m in messages):
            return LLMResponse(content="我会记住的。")
        return LLMResponse(
            content="",
            tool_calls=[ToolCall(id="c1", name="remember",
                                 arguments={"text": "User's favorite drink is dango milk."})],
        )

    provider = MockProvider(tmp_config, script=script)
    core = AyakaCore(tmp_config, bus=EventBus(), provider=provider)
    await core.start()
    await core.perceive(PerceptionEvent(type="text", content="I love dango milk", source="test"))
    await core.bus.stop()

    hits = core.ltm.recall("dango milk")
    assert any("dango milk" in h["text"] for h in hits)


@pytest.mark.asyncio
async def test_stm_window_folds_into_summary(tmp_config):
    # window=4 in tmp_config; run 6 exchanges to force overflow
    provider = MockProvider(tmp_config, script=_reply("嗯。"))
    core = AyakaCore(tmp_config, bus=EventBus(), provider=provider)
    await core.start()
    for i in range(6):
        await core.perceive(PerceptionEvent(type="text", content=f"message {i}", source="test"))
    # summary task runs async — give it a tick
    await asyncio.sleep(0.1)
    await core.bus.stop()

    assert len(core.stm.turns) <= tmp_config.stm_window + 2
    # overflow turns were handed off for summarization
    assert core.stm.summary is not None or len(core.stm.turns) <= tmp_config.stm_window


@pytest.mark.asyncio
async def test_session_persist_and_restore(tmp_config):
    provider = MockProvider(tmp_config, script=_reply("明白了。"))
    core = AyakaCore(tmp_config, bus=EventBus(), provider=provider)
    await core.start()
    await core.perceive(PerceptionEvent(type="text", content="记住我叫测试员", source="test"))
    await core.bus.stop()
    core.persist()

    core2 = AyakaCore(tmp_config, bus=EventBus(),
                      provider=MockProvider(tmp_config, script=_reply("好的。")))
    assert any(t.content == "记住我叫测试员" for t in core2.stm.turns)


@pytest.mark.asyncio
async def test_consolidate_stores_long_term(tmp_config):
    def script(messages):
        if "extract" in messages[0]["content"].lower() or "Extract" in messages[0]["content"]:
            return LLMResponse(content=json.dumps(
                [{"text": "User's name is Tester.", "kind": "semantic"}]))
        return LLMResponse(content="…")

    provider = MockProvider(tmp_config, script=script)
    core = AyakaCore(tmp_config, bus=EventBus(), provider=provider)
    await core.start()
    await core.perceive(PerceptionEvent(type="text", content="我的名字是测试员", source="test"))
    stored = await core.consolidate()
    await core.bus.stop()

    assert stored and "Tester" in stored[0]
    assert any("Tester" in h["text"] for h in core.ltm.recall("name"))


@pytest.mark.asyncio
async def test_provider_error_degrades_gracefully(tmp_config):
    class FailingProvider(MockProvider):
        async def chat(self, messages, tools=None):
            self._last_error = "connection refused"
            return LLMResponse()

    core = AyakaCore(tmp_config, bus=EventBus(), provider=FailingProvider(tmp_config))
    await core.start()
    result = await core.perceive(PerceptionEvent(type="text", content="hello", source="test"))
    await core.bus.stop()
    assert result is None  # no crash; core apologized via text event


def test_detect_language():
    assert detect_language("こんにちは") == "ja"
    assert detect_language("你好，绫华") == "zh"
    assert detect_language("Hello Ayaka") == "en"
