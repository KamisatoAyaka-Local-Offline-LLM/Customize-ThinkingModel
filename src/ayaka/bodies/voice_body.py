"""Voice body: speaks ExpressionEvents of kind 'speech'.

Engine chain (first available wins):
1. pocket-ayaka   — a TTS model trained on Kamisato Ayaka's actual voice
                    (models/pocket-ayaka/model.safetensors, CC BY-NC fan
                    project; zh/en, 24 kHz, CPU-realtime)
2. edge-tts       — cloud-quality generic voices (zh/ja/en)
3. pyttsx3        — fully offline SAPI5 fallback (Windows)
4. none           — degrade silently; core is unaffected
"""

from __future__ import annotations

import asyncio
import logging
import re
import subprocess
import tempfile
import time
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

AYAKA_MODEL_PATH = Path("models/pocket-ayaka/model.safetensors")

# strip markdown/asterisk actions that TTS should not read aloud
SPEAKABLE_RE = re.compile(r"[*_`#>\[\]()]")


class AyakaTTS:
    """pocket-ayaka — speaks in Kamisato Ayaka's own voice."""

    name = "pocket-ayaka"

    def __init__(self) -> None:
        import sys

        repo = Path(__file__).resolve().parents[3] / "models" / "pocket-ayaka-repo"
        if not repo.exists():
            raise FileNotFoundError(f"pocket-ayaka repo not found at {repo}")
        sys.path.insert(0, str(repo))
        from model import PocketAyaka

        self._tts = PocketAyaka.from_checkpoint(str(AYAKA_MODEL_PATH), device="cpu")

    def synth(self, text: str, out_path: Path) -> bool:
        import wave

        audio = self._tts.synthesize(text, temperature=0.3)  # 24 kHz float
        if audio is None or len(audio) == 0:
            return False
        import numpy as np

        pcm16 = (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)
        with wave.open(str(out_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(24000)
            wf.writeframes(pcm16.tobytes())
        return True


class VoiceBody:
    name = "voice"

    def __init__(self, config: Optional[Config] = None, cache_dir: str = "data/voice_cache") -> None:
        self.config = config or Config()
        self.cache_dir = Path(cache_dir)
        self._engine: Optional[str] = None
        self._ayaka_tts: Optional[AyakaTTS] = None
        self._unsub = None
        self._detect_engine()
        self._counter = 0

    def _detect_engine(self) -> None:
        pref = (getattr(self.config, "tts_engine", "auto") or "auto").lower()
        if pref == "none":
            return
        # 1. pocket-ayaka: Ayaka's real voice
        if pref in ("auto", "ayaka") and AYAKA_MODEL_PATH.exists():
            try:
                self._ayaka_tts = AyakaTTS()
                self._engine = "pocket-ayaka"
                log.info("voice: using pocket-ayaka (Kamisato Ayaka's voice)")
                return
            except Exception as exc:
                log.info("pocket-ayaka unavailable (%s); falling back", exc)
        if pref == "ayaka":
            return
        # 2. edge-tts
        try:
            import edge_tts  # noqa: F401

            self._engine = "edge"
            return
        except ImportError:
            pass
        # 3. pyttsx3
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
        try:
            if self._engine == "pocket-ayaka":
                await self._speak_ayaka(text)
            elif self._engine == "edge":
                await self._speak_edge(text, (event.metadata or {}).get("lang", "en"))
            elif self._engine == "pyttsx3":
                await self._speak_pyttsx3(text, (event.metadata or {}).get("lang", "en"))
        except Exception:
            log.exception("TTS playback failed")

    # --- pocket-ayaka: her real voice ---

    async def _speak_ayaka(self, text: str) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._counter += 1
        out = self.cache_dir / f"ayaka_{int(time.time())}_{self._counter}.wav"
        loop = asyncio.get_running_loop()
        ok = await loop.run_in_executor(None, self._ayaka_tts.synth, text, out)
        if ok:
            await self._play_file(out)

    async def _speak_edge(self, text: str, lang: str) -> None:
        import edge_tts

        voice = VOICE_BY_LANG.get(lang, VOICE_BY_LANG["en"])
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._counter += 1
        out = self.cache_dir / f"say_{int(time.time())}_{self._counter}.mp3"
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
        players = [
            ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", str(path)],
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
        # Windows fallback: PowerShell media player
        try:
            proc = await asyncio.create_subprocess_exec(
                "powershell", "-c",
                f"-c Add-Type -AssemblyName presentationCore; "
                f"$p = New-Object System.Windows.Media.MediaPlayer; "
                f"$p.Open('{path}'); Start-Sleep -Milliseconds 300; "
                f"$p.Play(); Start-Sleep -Milliseconds 50; "
                f"while ($p.Position -lt [TimeSpan]::Zero) {{ Start-Sleep -Milliseconds 100 }}; Start-Sleep 5",
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            await proc.wait()
        except Exception:
            log.warning("no audio player found for %s", path)

