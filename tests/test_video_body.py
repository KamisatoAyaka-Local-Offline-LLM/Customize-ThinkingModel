"""Video body tests: render a clip from a speech event and verify the file."""

import asyncio
import sys
from pathlib import Path

import pytest

pytest.importorskip("imageio", reason="imageio not installed")
pytest.importorskip("PIL", reason="Pillow not installed")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ayaka.event_bus import EventBus
from ayaka.events import ExpressionEvent
from ayaka.bodies.video_body import VideoBody


@pytest.mark.asyncio
async def test_video_body_renders_clip(tmp_path):
    body = VideoBody(out_dir=str(tmp_path / "video"))

    class FakeCore:
        bus = EventBus()

    core = FakeCore()
    body.attach(core)
    await core.bus.start()

    await core.bus.publish(ExpressionEvent(
        kind="expression", content={}, metadata={"mood": {"mood": "happy"}}))
    await core.bus.publish(ExpressionEvent(
        kind="speech", content="こんにちは、旅人。今日も良い一日でありますように。"))
    await asyncio.sleep(1.5)  # render happens in an executor
    await core.bus.stop()
    body.detach()

    clips = list((tmp_path / "video").glob("*.mp4"))
    assert clips, "no clip rendered"
    clip = clips[0]
    assert clip.stat().st_size > 1000
    # mood tracked: happy theme was applied
    assert body._mood == "happy"


@pytest.mark.asyncio
async def test_video_body_skips_non_speech(tmp_path):
    body = VideoBody(out_dir=str(tmp_path / "video"))

    class FakeCore:
        bus = EventBus()

    core = FakeCore()
    body.attach(core)
    await core.bus.start()
    await core.bus.publish(ExpressionEvent(kind="text", content="plain text"))
    await asyncio.sleep(0.3)
    await core.bus.stop()
    body.detach()
    assert not list((tmp_path / "video").glob("*.mp4"))
