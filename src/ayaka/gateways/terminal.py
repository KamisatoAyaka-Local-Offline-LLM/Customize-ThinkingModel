"""Terminal gateway: interactive CLI chat with Ayaka.

Replaces the original src/ayaka_ai.py loop, but through the full core
pipeline (memory, RAG, persona, event bus, bodies).
"""

from __future__ import annotations

import asyncio
import logging

from ..core import AyakaCore
from ..events import PerceptionEvent

log = logging.getLogger(__name__)

BANNER = "--- Ayaka is now online ({provider}) ---"


async def run_terminal(core: AyakaCore) -> None:
    print(BANNER.format(provider=core.provider.name))
    await core.start()
    loop = asyncio.get_running_loop()
    try:
        while True:
            user_input = await loop.run_in_executor(None, input, "You: ")
            if user_input.strip().lower() in {"exit", "quit"}:
                break
            if not user_input.strip():
                continue
            event = PerceptionEvent(type="text", content=user_input, source="terminal")
            await core.perceive(event)
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        print("\n--- Ayaka is going to rest. 晚安 ---")
        await core.stop()


def main() -> None:
    """Entry point: python -m ayaka.gateways.terminal"""
    from ..config import load_config

    logging.basicConfig(level=logging.INFO)
    config = load_config()
    core = AyakaCore(config)
    asyncio.run(run_terminal(core))


if __name__ == "__main__":
    main()
