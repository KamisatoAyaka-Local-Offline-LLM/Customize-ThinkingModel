"""Bodies: output adapters that render ExpressionEvents.

Each body subscribes to the event bus and renders what it can;
unavailable engines degrade to no-ops with a log line, so the core
never breaks because a body is missing.
"""

from .text_body import TextBody
from .voice_body import VoiceBody
from .avatar_body import AvatarBody
from .vtuber_body import VTubeStudioBody
from .video_body import VideoBody


def attach_default_bodies(core, enable_tts: bool = True, enable_avatar: bool = True,
                          enable_vtuber: bool = False, enable_video: bool = False):
    """Subscribe the standard body set to a running core.

    The vtuber body is opt-in (connects to VTube Studio on ws://127.0.0.1:8001
    when enabled; silently retries in the background if VTS is not running).
    The video body renders speech events to mp4 clips in data/video/.
    """
    bodies = [TextBody()]
    if enable_tts:
        bodies.append(VoiceBody())
    if enable_avatar:
        bodies.append(AvatarBody())
    if enable_vtuber:
        bodies.append(VTubeStudioBody())
    if enable_video:
        bodies.append(VideoBody())
    for body in bodies:
        body.attach(core)
    return bodies


__all__ = ["TextBody", "VoiceBody", "AvatarBody", "VTubeStudioBody", "VideoBody",
           "attach_default_bodies"]
