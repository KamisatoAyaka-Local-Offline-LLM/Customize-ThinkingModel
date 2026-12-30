"""Tests for the event bus, config loader, and reasoning provider factory."""

import asyncio

import pytest

from ayaka.config import Config, load_config
from ayaka.event_bus import EventBus
from ayaka.events import ExpressionEvent, PerceptionEvent
from ayaka.reasoning import get_provider
from ayaka.reasoning.provider import MockProvider, OnlineProvider, OllamaProvider


@pytest.mark.asyncio
async def test_bus_dispatch_and_filtering():
    bus = EventBus()
    got_all, got_text, got_channel = [], [], []
    bus.subscribe(lambda e: got_all.append(e))
    bus.subscribe(lambda e: got_text.append(e), event_type=ExpressionEvent)
    bus.subscribe(lambda e: got_channel.append(e), channel="ws")

    await bus.start()
    await bus.publish(PerceptionEvent(type="text", content="in"))
    await bus.publish(ExpressionEvent(kind="text", content="out", channel="api"))
    await bus.publish(ExpressionEvent(kind="speech", content="s", channel="ws"))
    await asyncio.sleep(0.05)
    await bus.stop()

    assert len(got_all) == 3
    assert len(got_text) == 2
    assert [e.content for e in got_channel] == ["s"]


@pytest.mark.asyncio
async def test_bus_handler_errors_do_not_propagate():
    bus = EventBus()
    seen = []

    async def boom(e):
        raise RuntimeError("boom")

    bus.subscribe(boom)
    bus.subscribe(lambda e: seen.append(e))
    await bus.start()
    await bus.publish(ExpressionEvent(kind="text", content="x"))
    await asyncio.sleep(0.05)
    await bus.stop()
    assert len(seen) == 1


def test_config_env_overrides(tmp_path, monkeypatch):
    monkeypatch.setenv("AYAKA_PROVIDER", "online")
    monkeypatch.setenv("AYAKA_ONLINE_MODEL", "glm-4-plus")
    monkeypatch.setenv("AYAKA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AYAKA_CONFIG", str(tmp_path / "nonexistent.yaml"))
    cfg = load_config()
    assert cfg.provider == "online"
    assert cfg.online_model == "glm-4-plus"
    assert cfg.data_dir == str(tmp_path)


def test_config_yaml_and_update():
    cfg = Config()
    cfg.update({"provider": "online", "languages": ["zh", "ja"], "bogus_key": 1})
    assert cfg.provider == "online"
    assert cfg.languages == ("zh", "ja")


def test_provider_factory():
    assert isinstance(get_provider(Config(provider="ollama")), OllamaProvider)
    assert isinstance(get_provider(Config(provider="online")), OnlineProvider)
    assert isinstance(get_provider(Config(provider="mock")), MockProvider)
    with pytest.raises(ValueError):
        get_provider(Config(provider="nope"))


@pytest.mark.asyncio
async def test_mock_provider_script_and_replies():
    from ayaka.reasoning.provider import LLMResponse

    p = MockProvider(Config(), replies=[LLMResponse(content="first"), LLMResponse(content="second")])
    r1 = await p.chat([{"role": "user", "content": "a"}])
    r2 = await p.chat([{"role": "user", "content": "b"}])
    assert r1.content == "first" and r2.content == "second"
    assert len(p.calls) == 2
