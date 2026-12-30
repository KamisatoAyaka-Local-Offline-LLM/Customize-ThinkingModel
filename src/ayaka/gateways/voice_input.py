"""Voice input gateway: microphone -> STT -> PerceptionEvent.

Engine chain (first available wins):
1. faster-whisper  — best accuracy, fully local (recommended install)
2. vosk            — roadmap Phase 2 choice, light and offline
3. none            — gateway not started

Record with sounddevice (roadmap Phase 2), fallback to wave file
monitoring. Push-to-talk free: simple energy-based segmentation —
records while audio exceeds a threshold, then processes the segment.
"""

from __future__ import annotations

import asyncio
import logging
import tempfile
import wave
from pathlib import Path
from typing import Optional

from ..core import AyakaCore
from ..events import PerceptionEvent

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000
BLOCK_MS = 30
SILENCE_TIMEOUT_MS = 1200     # stop after this much silence
SPEECH_ENERGY_THRESHOLD = 0.01


class VoiceInput:
    def __init__(self, core: AyakaCore) -> None:
        self.core = core
        self._engine: Optional[str] = None
        self._whisper_model = None  # loaded once, reused
        self._detect_engine()
        self._running = False

    def _detect_engine(self) -> None:
        for mod, name in (("faster_whisper", "whisper"), ("vosk", "vosk")):
            try:
                __import__(mod)
                self._engine = name
                return
            except ImportError:
                continue
        log.info("no STT engine available (install faster-whisper or vosk)")

    # --- transcription ---

    def _get_whisper(self):
        if self._whisper_model is None:
            from faster_whisper import WhisperModel

            self._whisper_model = WhisperModel("small", device="cpu", compute_type="int8")
        return self._whisper_model

    def transcribe(self, path: Path, lang: Optional[str] = None) -> str:
        if self._engine == "whisper":
            # PyAV (av>=15) breaks faster-whisper's file decode on this
            # Python; feed 16 kHz float32 numpy audio directly instead.
            import wave

            import numpy as np

            with wave.open(str(path), "rb") as wf:
                pcm = wf.readframes(wf.getnframes())
                audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
            segments, _ = self._get_whisper().transcribe(
                audio, language=lang or None, beam_size=1)
            return " ".join(s.text.strip() for s in segments).strip()
        if self._engine == "vosk":
            import json

            from vosk import Model, KaldiRecognizer

            model = Model(lang="small" if lang in (None, "en") else None)
            wf = wave.open(str(path), "rb")
            rec = KaldiRecognizer(model, wf.getframerate())
            while True:
                data = wf.readframes(4000)
                if len(data) == 0:
                    break
                rec.AcceptWaveform(data)
            return json.loads(rec.FinalResult()).get("text", "").strip()
        return ""

    # --- capture loop ---

    async def run(self) -> None:
        if self._engine is None:
            log.warning("voice input disabled: no STT engine")
            return
        try:
            import numpy as np
            import sounddevice as sd
        except ImportError:
            log.warning("voice input disabled: install sounddevice + numpy")
            return

        self._running = True
        loop = asyncio.get_running_loop()
        log.info("voice input online (%s) — speak after the beep-less silence", self._engine)

        block = int(SAMPLE_RATE * BLOCK_MS / 1000)
        buffer: list = []
        voiced_ms = 0
        silent_ms = 0
        recording = False

        def on_audio(indata, frames, time_info, status) -> None:
            nonlocal voiced_ms, silent_ms, recording
            # RawInputStream hands us a raw CFFI buffer; convert to ndarray
            audio = np.frombuffer(indata, dtype=np.float32)
            energy = float(abs(audio).mean())
            if energy > SPEECH_ENERGY_THRESHOLD:
                recording = True
                silent_ms = 0
                voiced_ms += BLOCK_MS
                buffer.append(audio.tobytes())
            elif recording:
                silent_ms += BLOCK_MS
                buffer.append(audio.tobytes())
                if silent_ms >= SILENCE_TIMEOUT_MS and voiced_ms > 300:
                    voiced_ms, silent_ms, recording = 0, 0, False
                    loop.call_soon_threadsafe(
                        asyncio.create_task,
                        self._process_chunk(b"".join(buffer)))
                    buffer.clear()
                elif silent_ms >= SILENCE_TIMEOUT_MS * 3:
                    recording = False
                    buffer.clear()

        with sd.RawInputStream(samplerate=SAMPLE_RATE, blocksize=block, channels=1,
                               dtype="float32", callback=on_audio):
            while self._running:
                await asyncio.sleep(0.1)

    async def _process_chunk(self, pcm: bytes) -> None:
        if len(pcm) < SAMPLE_RATE * 8 * 4 / 10:  # < ~0.8s of audio
            return
        tmp = Path(tempfile.gettempdir()) / "ayaka_stt.wav"
        import numpy as np

        audio = np.frombuffer(pcm, dtype=np.float32)
        pcm16 = (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)
        with wave.open(str(tmp), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(SAMPLE_RATE)
            wf.writeframes(pcm16.tobytes())
        try:
            text = await asyncio.get_running_loop().run_in_executor(
                None, self.transcribe, tmp
            )
        except Exception:
            log.exception("STT failed")
            return
        if text:
            log.info("heard: %s", text)
            event = PerceptionEvent(type="voice_transcript", content=text, source="mic")
            await self.core.perceive(event)

    def stop(self) -> None:
        self._running = False
