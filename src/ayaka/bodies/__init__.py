"""Bodies: output adapters that render ExpressionEvents.

Each body subscribes to the event bus and renders what it can;
unavailable engines degrade to no-ops with a log line, so the core
never breaks because a body is missing.
"""

from .text_body import TextBody
from .voice_body import VoiceBody
from .avatar_body import AvatarBody


def attach_default_bodies(core, enable_tts: bool = True, enable_avatar: bool = True):
    """Subscribe the standard body set to a running core."""
    bodies = [TextBody()]
    if enable_tts:
        bodies.append(VoiceBody())
    if enable_avatar:
        bodies.append(AvatarBody())
    for body in bodies:
        body.attach(core)
    return bodies


__all__ = ["TextBody", "VoiceBody", "AvatarBody", "attach_default_bodies"]
