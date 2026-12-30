"""Tests for the MCP server layer and the VTube Studio body contract."""

import asyncio
import json
import sys
from pathlib import Path

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ayaka.config import Config
from ayaka.core import AyakaCore
from ayaka.event_bus import EventBus
from ayaka.mcp.server import create_mcp_server
from ayaka.reasoning.provider import LLMResponse, MockProvider


def _core(tmp_config) -> AyakaCore:
    def script(messages):
        return LLMResponse(content="どうぞ、お話しください。")
    return AyakaCore(tmp_config, bus=EventBus(), provider=MockProvider(tmp_config, script=script))


@pytest.mark.asyncio
async def test_list_tools(tmp_config):
    server = create_mcp_server(_core(tmp_config))
    tools = await server.list_tools()
    names = {t.name for t in tools}
    assert {"ayaka.chat", "ayaka.remember", "ayaka.recall",
            "ayaka.set_fact", "ayaka.health", "ayaka.consolidate"} == names


@pytest.mark.asyncio
async def test_call_chat_roundtrip(tmp_config):
    core = _core(tmp_config)
    server = create_mcp_server(core)
    result = await server.call_tool("ayaka.chat", {"message": "Hello"})
    assert result.is_error is False
    assert "お話し" in result.content[0].text
    # conversation reached STM
    assert any(t.role == "user" and t.content == "Hello" for t in core.stm.turns)


@pytest.mark.asyncio
async def test_call_remember_and_recall(tmp_config):
    core = _core(tmp_config)
    server = create_mcp_server(core)
    r1 = await server.call_tool("ayaka.remember",
                                {"text": "The user plays the lyre on weekends.", "kind": "semantic"})
    assert json.loads(r1.content[0].text)["stored"] is True
    r2 = await server.call_tool("ayaka.recall", {"query": "music weekends"})
    hits = json.loads(r2.content[0].text)["memories"]
    assert any("lyre" in h["text"] for h in hits)


@pytest.mark.asyncio
async def test_call_set_fact_and_health(tmp_config):
    core = _core(tmp_config)
    server = create_mcp_server(core)
    await server.call_tool("ayaka.set_fact", {"key": "name", "value": "Tester"})
    r = await server.call_tool("ayaka.health", {})
    h = json.loads(r.content[0].text)
    assert h["provider"] == "mock"
    assert any(f["key"] == "name" for f in core.ltm.get_facts())


@pytest.mark.asyncio
async def test_call_unknown_tool_raises(tmp_config):
    from mcp.server.mcpserver.exceptions import ToolError

    server = create_mcp_server(_core(tmp_config))
    with pytest.raises(ToolError):
        await server.call_tool("ayaka.nope", {})


# ----------------------------------------------------------------------
# VTube Studio body contract test against a fake VTS websocket server
# ----------------------------------------------------------------------

@pytest.mark.asyncio
async def test_vtuber_body_drives_fake_vts(tmp_config, tmp_path):
    import websockets

    from ayaka.bodies.vtuber_body import VTubeStudioBody
    from ayaka.events import ExpressionEvent

    received: list[dict] = []

    async def fake_vts(ws):
        async for raw in ws:
            msg = json.loads(raw)
            received.append(msg)
            if msg["messageType"] == "AuthenticationTokenRequest":
                await ws.send(json.dumps({
                    "apiName": "VTubeStudioPublicAPI",
                    "messageType": "AuthenticationTokenResponse",
                    "requestID": msg["requestID"],
                    "data": {"authenticationToken": "fake-token"},
                }))
            elif msg["messageType"] == "AuthenticationRequest":
                await ws.send(json.dumps({
                    "apiName": "VTubeStudioPublicAPI",
                    "messageType": "AuthenticationResponse",
                    "requestID": msg["requestID"],
                    "data": {"authenticated": True},
                }))
            elif msg["messageType"] == "TextStartRequest":
                await ws.send(json.dumps({
                    "apiName": "VTubeStudioPublicAPI",
                    "messageType": "TextStartResponse",
                    "requestID": msg["requestID"],
                    "data": {"textId": "t1"},
                }))
            elif msg["messageType"] == "HotkeyTriggerRequest":
                await ws.send(json.dumps({
                    "apiName": "VTubeStudioPublicAPI",
                    "messageType": "HotkeyTriggerResponse",
                    "requestID": msg["requestID"],
                    "data": {"hotkeyID": msg["data"]["hotkeyID"]},
                }))

    async with websockets.serve(fake_vts, "127.0.0.1", 0) as wss:
        port = wss.sockets[0].getsockname()[1]
        body = VTubeStudioBody(url=f"ws://127.0.0.1:{port}",
                               token_file=str(tmp_path / "vts_token.txt"))

        # minimal fake core: just a bus
        class FakeCore:
            bus = EventBus()

        core = FakeCore()
        body.attach(core)
        await core.bus.start()  # run the dispatch loop so handlers fire
        await asyncio.wait_for(body._connected.wait(), timeout=5)

        # speech -> lipsync
        await core.bus.publish(ExpressionEvent(kind="speech", content="こんにちは、旅人。"))
        await asyncio.sleep(0.2)
        # expression -> mood hotkey
        await core.bus.publish(ExpressionEvent(
            kind="expression", content={}, metadata={"mood": {"mood": "excited"}}))
        await asyncio.sleep(0.2)

        body.detach()
        await core.bus.stop()

    types = [m["messageType"] for m in received]
    # fresh token file -> full handshake: token request, auth, then lipsync
    assert "AuthenticationTokenRequest" in types
    assert "AuthenticationRequest" in types
    assert "TextStartRequest" in types
    hotkey = next((m for m in received if m["messageType"] == "HotkeyTriggerRequest"), None)
    assert hotkey and hotkey["data"]["hotkeyID"] == "AyakaExcited"
