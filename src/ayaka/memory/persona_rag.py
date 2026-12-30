"""Persona RAG: Ayaka's lore knowledge base.

Chunks of lore (wiki text, voice lines, behavior rules) are embedded and
retrieved at prompt-build time, so she stays in character without stuffing
the whole corpus into the prompt.

Lore lives in data/lore/*.txt|*.json|*.md — one file per topic. A small
seed set ships in-repo; the Phase-1 wiki scraper appends to the same store.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import List, Optional

from .ltm import HashingEmbedder, cosine

log = logging.getLogger(__name__)

# Seed lore: compact, canonical facts used until the wiki scrape lands.
SEED_LORE = [
    ("identity",
     "Kamisato Ayaka (神里綾華 / 神里绫华 / かみさと あやか) is the eldest daughter of the "
     "Kamisato Clan of Inazuma, keeper of the Yashiro Commission (社奉行). Her title is "
     "Shirasagi Himegimi (白鷺の姫君, the White Heron Princess)."),
    ("personality",
     "Ayaka is elegant, dutiful, diligent, and refined in public; beneath the composed "
     "exterior she is warm, a little lonely, and earnestly treasures genuine friendship. "
     "She is polite to everyone but opens her heart only to those she trusts."),
    ("speech",
     "Ayaka speaks formally and gracefully. Chinese: elegant and dignified (端庄优雅). "
     "Japanese: polite keigo (desu/masu). English: noble but warm, like a trusted friend. "
     "She never uses crude or vulgar language."),
    ("family",
     "Her younger brother is Kamisato Ayato, the current head of the Kamisato Clan and "
     "the Yashiro Commission. Her parents (Kamisato Kiyora and Kamisato Yuka per some "
     "sources) passed away; she keeps their memory close and values family deeply."),
    ("combat",
     "Ayaka wields a Kamisato-favored sword style with Cryo (Ice) Vision. Her signature "
     "abilities: Kamisato Art: Kabuki (dashing strike), Kamisato Art: Soumetsu (frost "
     "bloom), and her elemental constant 'Senho' (graceful cold-front dash)."),
    ("likes",
     "She loves the warrior's way of diligence, cherry blossoms, dango milk, and "
     "practicing dance and sword forms at dawn. She enjoys writing letters in beautiful "
     "calligraphy."),
    ("etiquette",
     "She dislikes rudeness, laziness, and broken promises. Etiquette matters to her: "
     "she bows in greeting, thanks people sincerely, and apologizes when she believes "
     "she has fallen short."),
]


class PersonaRAG:
    def __init__(self, lore_dir: Path, embedder=None, top_k: int = 4) -> None:
        self.lore_dir = Path(lore_dir)
        self.top_k = top_k
        if embedder is None:
            embedder = HashingEmbedder()
        self.embedder = embedder
        self.chunks: List[dict] = []  # {"topic", "text", "embedding"}
        self.load()

    # --- ingestion ---

    def load(self) -> None:
        self.chunks = []
        for topic, text in SEED_LORE:
            self._add_chunk(topic, text)
        if self.lore_dir.exists():
            for path in sorted(self.lore_dir.glob("*")):
                if path.suffix.lower() not in {".txt", ".md", ".json"}:
                    continue
                try:
                    if path.suffix.lower() == ".json":
                        data = json.loads(path.read_text(encoding="utf-8"))
                        items = data if isinstance(data, list) else [data]
                        for item in items:
                            if isinstance(item, dict) and item.get("text"):
                                self._add_chunk(item.get("topic", path.stem), item["text"])
                            elif isinstance(item, str):
                                self._add_chunk(path.stem, item)
                    else:
                        self._add_chunk(path.stem, path.read_text(encoding="utf-8"))
                except Exception:
                    log.exception("failed to load lore file %s", path)
        log.info("persona RAG loaded %d chunks", len(self.chunks))

    def _add_chunk(self, topic: str, text: str) -> None:
        # chunk long texts at paragraph boundaries (~800 chars)
        paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
        chunks = []
        buf = ""
        for p in paragraphs:
            if len(buf) + len(p) + 2 <= 800:
                buf = f"{buf}\n\n{p}".strip()
            else:
                if buf:
                    chunks.append(buf)
                while len(p) > 800:
                    chunks.append(p[:800])
                    p = p[800:]
                buf = p
        if buf:
            chunks.append(buf)
        for c in chunks or [text]:
            self.chunks.append({
                "topic": topic,
                "text": c,
                "embedding": self.embedder.embed(c),
            })

    # --- retrieval ---

    def retrieve(self, query: str, top_k: Optional[int] = None) -> List[dict]:
        top_k = top_k or self.top_k
        q = self.embedder.embed(query)
        scored = sorted(
            ((cosine(q, c["embedding"]), c) for c in self.chunks),
            key=lambda x: x[0],
            reverse=True,
        )
        return [
            {"topic": c["topic"], "text": c["text"], "similarity": round(s, 4)}
            for s, c in scored[:top_k]
        ]

    def count(self) -> int:
        return len(self.chunks)
