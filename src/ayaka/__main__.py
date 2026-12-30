"""Ayaka application entry point.

Usage:
  python -m ayaka                    # terminal chat (default)
  python -m ayaka hub                # FastAPI hub (REST + WebSocket)
  python -m ayaka voice              # terminal chat + mic voice input
  python -m ayaka full               # hub + avatar + voice in/out (everything)
"""

from __future__ import annotations

import asyncio
import logging
import sys


async def run_mode(mode: str) -> None:
    from .bodies import attach_default_bodies
    from .config import load_config
    from .core import AyakaCore

    config = load_config()
    core = AyakaCore(config)
    await core.start()
    bodies = attach_default_bodies(core, enable_tts=config.tts_enabled,
                                   enable_avatar=False)

    if mode == "hub":
        import uvicorn

        from .gateways.hub_api import create_app

        app = create_app(config, core=core)
        # app lifecycle manages core.start/stop; ours is already started —
        # create_app reuses the passed core via app.state
        config_uvicorn = uvicorn.Config(app, host=config.hub_host, port=config.hub_port,
                                        log_level="info")
        server = uvicorn.Server(config_uvicorn)
        await server.serve()
        return

    if mode in ("voice", "full"):
        from .gateways.voice_input import VoiceInput

        voice_in = VoiceInput(core)
        asyncio.get_running_loop().create_task(voice_in.run())
        if mode == "voice":
            await _terminal_loop(core)
            voice_in.stop()
            return

    if mode == "full":
        # avatar window with input routing replaces the terminal
        avatar_bodies = attach_default_bodies(
            core, enable_tts=config.tts_enabled,
            enable_avatar=config.avatar_enabled,
            enable_vtuber=config.vtuber_enabled,
            enable_video=config.video_enabled,
        )
        from .gateways.hub_api import create_app

        import uvicorn

        app = create_app(config, core=core)
        server = uvicorn.Server(uvicorn.Config(app, host=config.hub_host,
                                               port=config.hub_port, log_level="info"))
        await server.serve()

    if mode == "terminal":
        await _terminal_loop(core)


async def _terminal_loop(core) -> None:
    from .gateways.terminal import run_terminal

    await run_terminal(core)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    mode = sys.argv[1] if len(sys.argv) > 1 else "terminal"
    if mode not in {"terminal", "hub", "voice", "full"}:
        print(__doc__)
        sys.exit(2)
    try:
        asyncio.run(run_mode(mode))
    except KeyboardInterrupt:
        print("\n--- interrupted, 晚安 ---")


if __name__ == "__main__":
    main()
