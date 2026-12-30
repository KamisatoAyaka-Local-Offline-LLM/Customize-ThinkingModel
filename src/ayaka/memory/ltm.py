"""Long-term memory: vector-indexed episodic & semantic memories over
SQLite (portable, Pi-friendly). Uses a pluggable embedder:

- FastEmbed (ONNX, fully local) when available — recommended.
- Hashing embedder fallback so tests and CI run with zero deps.

Consolidation ("sleep"): at session end the core turns raw turns into
distilled memories (episodic + facts) and stores them here.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,             -- episodic | semantic | relationship
    text TEXT NOT NULL,
    embedding BLOB,                 -- float32 array
    score REAL DEFAULT 0,           -- importance score
    created_at REAL NOT NULL,
    last_accessed REAL,
    access_count INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS facts (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memories_kind ON memories(kind);
"""


# --------------------------------------------------------------------------
# Embedders
# --------------------------------------------------------------------------

class HashingEmbedder:
    """Deterministic bag-of-words hashing embedder. Zero dependencies,
    decent for small corpora, used as fallback and in tests."""

    def __init__(self, dim: int = 1024) -> None:
        self.dim = dim

    def embed(self, text: str) -> List[float]:
        import hashlib
        import struct

        vec = [0.0] * self.dim
        for token in _tokenize(text):
            h = hashlib.md5(token.encode("utf-8")).digest()
            idx = struct.unpack("<Q", h[:8])[0] % self.dim
            sign = 1.0 if h[8] % 2 == 0 else -1.0
            vec[idx] += sign
        norm = sum(v * v for v in vec) ** 0.5 or 1.0
        return [v / norm for v in vec]


class FastEmbedEmbedder:
    """Local ONNX embeddings via fastembed (optional install)."""

    def __init__(self, model: str = "BAAI/bge-small-en-v1.5") -> None:
        from fastembed import TextEmbedding

        self._model = TextEmbedding(model_name=model)

    def embed(self, text: str) -> List[float]:
        return list(next(self._model.embed([text])))


def _tokenize(text: str) -> List[str]:
    """Word tokens for non-CJK, plus character bigrams for CJK — so
    '綾華' matches inside '神里綾華と申します' etc."""
    import re

    words = re.findall(r"\w+", text.lower(), re.UNICODE)
    tokens: List[str] = []
    for w in words:
        if any("\u4e00" <= ch <= "\u9fff" or "\u3040" <= ch <= "\u30ff" for ch in w):
            tokens.append(w)
            if len(w) > 1:
                tokens.extend(w[i:i + 2] for i in range(len(w) - 1))
        else:
            tokens.append(w)
    return tokens


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


# --------------------------------------------------------------------------
# Long-term memory store
# --------------------------------------------------------------------------

class LongTermMemory:
    def __init__(self, path: Path, embedder=None, top_k: int = 5) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.top_k = top_k
        if embedder is None:
            try:
                embedder = FastEmbedEmbedder()
                log.info("LTM using fastembed embeddings")
            except Exception:
                embedder = HashingEmbedder()
                log.info("LTM using hashing embedder fallback")
        self.embedder = embedder
        self._db = sqlite3.connect(str(self.path), check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(SCHEMA)
        self._db.commit()

    # --- write side ---

    def remember(self, text: str, kind: str = "episodic", score: float = 0.5) -> int:
        emb = self.embedder.embed(text)
        import array

        blob = array.array("f", emb).tobytes()
        cur = self._db.execute(
            "INSERT INTO memories (kind, text, embedding, score, created_at) VALUES (?,?,?,?,?)",
            (kind, text, blob, score, time.time()),
        )
        self._db.commit()
        return cur.lastrowid

    def set_fact(self, key: str, value: str) -> None:
        self._db.execute(
            "INSERT INTO facts (key, value, updated_at) VALUES (?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (key, value, time.time()),
        )
        self._db.commit()

    # --- read side ---

    def recall(self, query: str, kind: Optional[str] = None, top_k: Optional[int] = None) -> List[dict]:
        top_k = top_k or self.top_k
        rows = self._db.execute(
            "SELECT id, kind, text, embedding, score, created_at FROM memories"
            + (" WHERE kind=?" if kind else "")
            + " ORDER BY created_at DESC",
            (kind,) if kind else (),
        ).fetchall()
        import array

        q = self.embedder.embed(query)
        scored: List[Tuple[float, dict]] = []
        for row in rows:
            row_id, rkind, text, blob, score, created = row
            emb = list(array.array("f", blob)) if blob else []
            sim = cosine(q, emb)
            # recency bonus: memories from the last 7 days get a boost
            recency = max(0.0, 1.0 - (time.time() - created) / (7 * 86400)) * 0.1
            ranked = sim + recency + score * 0.1
            scored.append((ranked, {
                "id": row_id, "kind": rkind, "text": text,
                "similarity": round(sim, 4), "score": score,
                "created_at": created,
            }))
        scored.sort(key=lambda x: x[0], reverse=True)
        for _, item in scored[:top_k]:
            self._db.execute(
                "UPDATE memories SET last_accessed=?, access_count=access_count+1 WHERE id=?",
                (time.time(), item["id"]),
            )
        self._db.commit()
        return [item for _, item in scored[:top_k]]

    def get_facts(self) -> List[dict]:
        rows = self._db.execute("SELECT key, value, updated_at FROM facts ORDER BY key").fetchall()
        return [{"key": k, "value": v, "updated_at": t} for k, v, t in rows]

    # --- maintenance ---

    def count(self) -> int:
        return self._db.execute("SELECT COUNT(*) FROM memories").fetchone()[0]

    def close(self) -> None:
        self._db.close()
