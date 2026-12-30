"""Voice body: speaks ExpressionEvents of kind 'speech'.

Engine chain (first available wins, per confirmed decision — voice
output is a first-class body):
1. edge-tts      — cloud-quality, zero install beyond pip (default)
2. pyttsx3       — fully offline SAPI5 (Windows) fallback
3. none          — degrade silently; core is unaffected

Language-appropriate voices: zh-CN-xiaoyi, ja-JP-Nanami, en-US-...
"""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path
from typing import Optional

from ..config import Config
from ..event_bus import EventBus
from ..events import ExpressionEvent

log = logging.getLogger(__name__)

VOICE_BY_LANG = {
    "zh": "zh-CN-XiaoyiNeural",   # graceful female, fits Ayaka's register
    "ja": "ja-JP-NanamiNeural",
    "en": "en-US-AriaNeural",
}

# strip markdown/asterisk actions that TTS should not read aloud
SPEAKABLE_RE = re.compile(r"[*_`#>\[\]()]")


class VoiceBody:
    name = "voice"

    def __init__(self, config: Optional[Config] = None, cache_dir: str = "data/voice_cache") -> None:
        self.config = config or Config()
        self.cache_dir = Path(cache_dir)
        self._engine: Optional[str] = None
        self._tts = None
        self._unsub = None
        self._detect_engine()

    def _detect_engine(self) -> None:
        if self.config.tts_engine == "none":
            return
        try:
            import edge_tts  # noqa: F401

            self._engine = "edge"
            return
        except ImportError:
            pass
        try:
            import pyttsx3  # noqa: F401

            self._engine = "pyttsx3"
        except ImportError:
            log.info("no TTS engine available; voice body is a no-op")

    # --- lifecycle ---

    def attach(self, core) -> None:
        bus: EventBus = core.bus
        self._unsub = bus.subscribe(self.on_event, event_type=ExpressionEvent)

    def detach(self) -> None:
        if self._unsub:
            self._unsub()

    # --- rendering ---

    async def on_event(self, event: ExpressionEvent) -> None:
        if event.kind != "speech" or not isinstance(event.content, str):
            return
        if not event.content.strip() or self._engine is None:
            return
        text = SPEAKABLE_RE.sub(" ", event.content).strip()
        if not text:
            return
        lang = (event.metadata or {}).get("lang", "en")
        try:
            if self._engine == "edge":
                await self._speak_edge(text, lang)
            elif self._engine == "pyttsx3":
                await self._speak_pyttsx3(text, lang)
        except Exception:
            log.exception("TTS playback failed")

    async def _speak_edge(self, text: str, lang: str) -> None:
        import edge_tts

        voice = VOICE_BY_LANG.get(lang, VOICE_BY_LANG["en"])
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        out = self.cache_dir / f"say_{asyncio.current_task().get_name()}.mp3"
        communicate = edge_tts.Communicate(text, voice)
        await communicate.save(str(out))
        await self._play_file(out)

    async def _speak_pyttsx3(self, text: str, lang: str) -> None:
        import pyttsx3

        def _run() -> None:
            engine = pyttsx3.init()
            rate = engine.getProperty("rate")
            engine.setProperty("rate", int(rate * 0.95))
            engine.say(text)
            engine.runAndWait()

        await asyncio.get_running_loop().run_in_executor(None, _run)

    async def _play_file(self, path: Path) -> None:
        """Play an audio file with the first available player."""
        import subprocess

        players = [
            ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", str(path)],
            ["powershell", "-c",
             f"(New-Object Media.SoundPlayer '{path}').PlaySync();"],
        ]
        for cmd in players:
            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
                )
                await proc.wait()
                if proc.returncode == 0:
                    return
            except FileNotFoundError:
                continue
        log.warning("no audio player found for %s", path)
