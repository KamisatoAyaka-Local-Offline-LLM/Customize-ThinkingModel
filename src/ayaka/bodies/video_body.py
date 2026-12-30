"""Video body: generates short animated video clips of Ayaka speaking.

When the core emits speech events, this body renders a video clip —
an animated Ayaka card (gradient background, mood-tinted theme, her
name, snowflake motif, and the spoken text as subtitles) — and saves
it to data/video/. The clip formats are intentionally dependency-light
(Pillow frames -> imageio mp4) so it works offline everywhere; a
Live2D/SoVITS rendering pipeline can replace the frame source later
behind the same ExpressionEvent contract.

Events consumed:
  speech     -> generate a clip of her "saying" the text (subtitles)
  expression -> update the mood theme used by subsequent clips
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from pathlib import Path
from typing import Optional

from ..event_bus import EventBus
from ..events import ExpressionEvent

log = logging.getLogger(__name__)

MOOD_COLORS = {
    "serene": ((168, 216, 234), (58, 92, 134)),
    "happy": ((255, 230, 168), (180, 120, 40)),
    "melancholic": ((195, 184, 224), (80, 70, 120)),
    "worried": ((240, 200, 168), (150, 90, 60)),
    "excited": ((255, 184, 200), (160, 60, 90)),
    "flustered": ((255, 208, 208), (150, 80, 80)),
}

MOOD_FACES = {
    "serene": "( ‵▽′)ゞ", "happy": "(◕‿◕✿)", "melancholic": "(╥﹏╥)",
    "worried": "(・–・;)", "excited": "(*≧▽≦)", "flustered": "(⁄ ⁄>⁄ ▽ ⁄<⁄ ⁄)",
}

WIDTH, HEIGHT = 640, 360
FPS = 10


class VideoBody:
    name = "video"

    def __init__(self, out_dir: str = "data/video") -> None:
        self.out_dir = Path(out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self._unsub = None
        self._mood = "serene"
        self._busy = False

    # --- lifecycle ---

    def attach(self, core) -> None:
        bus: EventBus = core.bus
        self._unsub = bus.subscribe(self.on_event, event_type=ExpressionEvent)

    def detach(self) -> None:
        if self._unsub:
            self._unsub()

    # --- event handling ---

    async def on_event(self, event: ExpressionEvent) -> None:
        if event.kind == "expression":
            mood = (event.metadata or {}).get("mood", {}).get("mood")
            if mood:
                self._mood = mood
        elif event.kind == "speech" and isinstance(event.content, str) and event.content.strip():
            if self._busy:
                return
            self._busy = True
            try:
                text = event.content.strip()[:120]
                path = await asyncio.get_running_loop().run_in_executor(
                    None, self._render_clip, text, self._mood)
                log.info("video body rendered clip: %s", path)
            except Exception:
                log.exception("video body failed to render clip")
            finally:
                self._busy = False

    # --- rendering ---

    def _render_clip(self, text: str, mood: str) -> Optional[str]:
        try:
            import imageio.v2 as imageio
            from PIL import Image, ImageDraw, ImageFont
        except ImportError:
            log.info("video body inactive: install imageio + Pillow")
            return None

        top, bottom = MOOD_COLORS.get(mood, MOOD_COLORS["serene"])
        face = MOOD_FACES.get(mood, MOOD_FACES["serene"])
        subtitle_lines = self._wrap(text, width=42)

        def font(size: int, bold: bool = False):
            candidates = [
                "C:/Windows/Fonts/msyhbd.ttc" if bold else "C:/Windows/Fonts/msyh.ttc",
                "C:/Windows/Fonts/seguiemj.ttf",
                "C:/Windows/Fonts/arial.ttf",
            ]
            for path in candidates:
                if Path(path).exists():
                    try:
                        return ImageFont.truetype(path, size)
                    except Exception:
                        continue
            return ImageFont.load_default()

        name_font = font(30, bold=True)
        face_font = font(52, bold=True)
        sub_font = font(20)

        def frame(t: float) -> "Image.Image":
            img = Image.new("RGB", (WIDTH, HEIGHT))
            draw = ImageDraw.Draw(img)
            # vertical gradient
            for y in range(HEIGHT):
                f = y / HEIGHT
                color = tuple(int(top[i] * (1 - f) + bottom[i] * f) for i in range(3))
                draw.line([(0, y), (WIDTH, y)], fill=color)
            # drifting snowflakes (deterministic per t)
            import random

            rng = random.Random(int(t * 10))
            for _ in range(24):
                x = rng.randint(0, WIDTH)
                y = (rng.randint(0, HEIGHT) + int(t * 30)) % HEIGHT
                r = rng.randint(1, 3)
                draw.ellipse([x - r, y - r, x + r, y + r], fill=(255, 255, 255, 180))
            # nameplate + face
            draw.text((24, 20), "Kamisato Ayaka · 神里綾華", font=name_font, fill=(255, 255, 255))
            w = draw.textlength(face, font=face_font)
            draw.text(((WIDTH - w) / 2, 110), face, font=face_font, fill=(255, 255, 255))
            # subtitle band: reveal text over time
            draw.rounded_rectangle([20, HEIGHT - 110, WIDTH - 20, HEIGHT - 20],
                                   radius=10, fill=(20, 24, 40, 200))
            lines_shown = max(1, min(len(subtitle_lines), int(t * 2) + 1))
            for i, line in enumerate(subtitle_lines[:lines_shown]):
                draw.text((34, HEIGHT - 100 + i * 26), line, font=sub_font,
                          fill=(232, 236, 245))
            # progress hairline
            draw.line([(0, HEIGHT - 4), (int(WIDTH * t / duration), HEIGHT - 4)],
                      fill=(255, 255, 255), width=3)
            return img

        duration = max(2.0, min(12.0, 1.0 + 0.5 * len(subtitle_lines)))
        frames = int(duration * FPS)

        stamp = time.strftime("%Y%m%d_%H%M%S")
        digest = hashlib.md5(text.encode("utf-8")).hexdigest()[:6]
        out_path = str(self.out_dir / f"ayaka_{stamp}_{digest}.mp4")
        writer = imageio.get_writer(out_path, fps=FPS)
        try:
            import numpy as np

            for i in range(frames):
                writer.append_data(np.asarray(frame(i / FPS)))
        finally:
            writer.close()
        return out_path

    @staticmethod
    def _wrap(text: str, width: int) -> list:
        lines, current = [], ""
        for ch in text:
            current += ch
            if len(current) >= width:
                lines.append(current)
                current = ""
        if current:
            lines.append(current)
        return lines[:4]
