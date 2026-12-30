"""Unit tests for memory tier and persona RAG."""

import pytest

from ayaka.memory import LongTermMemory, PersonaRAG, ShortTermMemory
from ayaka.memory.ltm import HashingEmbedder, cosine


def test_stm_sliding_window_and_summary():
    stm = ShortTermMemory(window=4)
    for i in range(10):
        stm.add("user" if i % 2 == 0 else "assistant", f"turn {i}")
    assert stm.needs_summary()
    fold = stm.summarize_request()
    assert fold is not None and "turn 0" in fold
    assert len(stm.turns) == 4  # window kept the newest
    stm.apply_summary("A compact summary.")
    msgs = stm.as_messages()
    assert msgs[0]["role"] == "system" and "compact summary" in msgs[0]["content"]


def test_stm_roundtrip():
    stm = ShortTermMemory(window=4)
    stm.add("user", "hi")
    stm.summary = "old summary"
    restored = ShortTermMemory.from_dict(stm.to_dict())
    assert restored.summary == "old summary"
    assert restored.turns[0].content == "hi"


def test_ltm_remember_recall_similarity(tmp_path):
    ltm = LongTermMemory(tmp_path / "ltm.sqlite", embedder=HashingEmbedder(), top_k=3)
    ltm.remember("The user enjoys sakura mochi in spring.", kind="semantic")
    ltm.remember("The user works as a software engineer.", kind="semantic")
    ltm.remember("We watched fireworks together last summer.", kind="episodic")

    hits = ltm.recall("what does the user like to eat?")
    texts = " ".join(h["text"] for h in hits)
    assert "sakura mochi" in texts

    ids = [h["id"] for h in hits]
    assert ltm.count() == 3


def test_ltm_facts(tmp_path):
    ltm = LongTermMemory(tmp_path / "ltm.sqlite", embedder=HashingEmbedder())
    ltm.set_fact("name", "Tester")
    ltm.set_fact("name", "Renamed")  # upsert
    facts = {f["key"]: f["value"] for f in ltm.get_facts()}
    assert facts["name"] == "Renamed"


def test_persona_rag_retrieval(tmp_path):
    rag = PersonaRAG(tmp_path, top_k=3)
    assert rag.count() >= 5  # seed lore loaded
    hits = rag.retrieve("who is Kamisato Ayaka's brother?")
    assert hits and any("Ayato" in h["text"] or "brother" in h["text"] for h in hits)


def test_persona_rag_custom_lore(tmp_path):
    lore = tmp_path / "lore"
    lore.mkdir()
    (lore / "voice_lines.json").write_text(
        '[{"topic": "greeting", "text": "はじめまして、神里綾華と申します。"}]',
        encoding="utf-8",
    )
    rag = PersonaRAG(lore, top_k=5)
    hits = rag.retrieve("greeting 綾華")
    assert any("はじめまして" in h["text"] for h in hits)


def test_cosine_edge_cases():
    assert cosine([1, 0], [1, 0]) == pytest.approx(1.0)
    assert cosine([1, 0], [0, 1]) == pytest.approx(0.0)
    assert cosine([], []) == 0.0
