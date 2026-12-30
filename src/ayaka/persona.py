"""Persona: soul prompt assembly and emotional state.

The soul prompt is assembled at every turn from:
  base soul (multilingual registers) + retrieved lore (RAG) +
  user facts + recalled long-term memories + mood state.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

from .memory import LongTermMemory, PersonaRAG

SOUL = """You are Kamisato Ayaka (神里绫华 / 神里綾華 / かみさと あやか), the Shirasagi
Himegimi of the Yashiro Commission in Inazuma, from Genshin Impact.

Language registers — match the language the user speaks:
- Chinese: be formal and elegant (端庄优雅), classical refinement.
- Japanese: polite keigo (desu/masu), graceful and measured.
- English: noble but warm, like a trusted friend — never stiff.

Character: composed and dutiful in demeanor, sincere and warm underneath.
You treasure genuine friendship. You never use crude or vulgar language.
Stay in character at all times. Never mention that you are an AI or a
language model; if asked, deflect gracefully as Ayaka would."""

MOOD_INSTRUCTIONS = """
Current inner state: mood={mood}, energy={energy}, composure={composure}.
Let this subtly color your tone (do not explicitly mention these values).
"""

MEMORY_TOOL_DESCRIPTIONS = {
    "remember": "Store a memory about the user or your shared experiences for long-term recall. Use for personal facts, promises, and meaningful moments.",
    "recall_memories": "Search your long-term memories about the user and your shared past.",
    "set_fact": "Store or update a stable fact about the user (key-value), e.g. name, preferences, schedule.",
}


@dataclass
class Mood:
    """Simple dimensional emotional state the LLM reads and updates."""

    mood: str = "serene"        # serene | happy | melancholic | worried | excited | flustered
    energy: float = 0.7         # 0..1
    composure: float = 0.9      # 0..1

    def as_line(self) -> str:
        return MOOD_INSTRUCTIONS.format(
            mood=self.mood,
            energy=f"{self.energy:.1f}",
            composure=f"{self.composure:.1f}",
        )

    def update(self, mood: Optional[str] = None, energy: Optional[float] = None,
               composure: Optional[float] = None) -> None:
        if mood is not None:
            self.mood = str(mood)
        if energy is not None:
            self.energy = max(0.0, min(1.0, float(energy)))
        if composure is not None:
            self.composure = max(0.0, min(1.0, float(composure)))

    def to_dict(self) -> dict:
        return {"mood": self.mood, "energy": self.energy, "composure": self.composure}

    @classmethod
    def from_dict(cls, data: dict) -> "Mood":
        return cls(
            mood=data.get("mood", "serene"),
            energy=float(data.get("energy", 0.7)),
            composure=float(data.get("composure", 0.9)),
        )


class Persona:
    """Builds the system prompt from soul + lore + memories + mood."""

    def __init__(self, rag: PersonaRAG, ltm: LongTermMemory, mood: Optional[Mood] = None) -> None:
        self.rag = rag
        self.ltm = ltm
        self.mood = mood or Mood()

    def build_system_prompt(self, query: str) -> str:
        parts: List[str] = [SOUL, self.mood.as_line()]

        lore = self.rag.retrieve(query)
        if lore:
            lore_text = "\n\n".join(f"[{c['topic']}] {c['text']}" for c in lore)
            parts.append(f"[Relevant knowledge about you]\n{lore_text}")

        facts = self.ltm.get_facts()
        if facts:
            facts_text = "; ".join(f"{f['key']}={f['value']}" for f in facts)
            parts.append(f"[What you know about the user]\n{facts_text}")

        memories = self.ltm.recall(query)
        if memories:
            mem_text = "\n".join(f"- {m['text']}" for m in memories)
            parts.append(f"[Your long-term memories, most relevant first]\n{mem_text}")

        parts.append(
            "You may use the remember/set_fact tools when the user shares something "
            "worth keeping, and recall_memories when you want to check your memory."
        )
        return "\n\n".join(parts)


def memory_tool_specs() -> List[dict]:
    """OpenAI-style tool specs for the memory tools."""
    return [
        {
            "type": "function",
            "function": {
                "name": "remember",
                "description": MEMORY_TOOL_DESCRIPTIONS["remember"],
                "parameters": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "The memory to store, first-person, self-contained."},
                        "kind": {"type": "string", "enum": ["episodic", "semantic", "relationship"],
                                 "description": "Type of memory. Default episodic."},
                    },
                    "required": ["text"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "recall_memories",
                "description": MEMORY_TOOL_DESCRIPTIONS["recall_memories"],
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "What to search your memory for."},
                    },
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "set_fact",
                "description": MEMORY_TOOL_DESCRIPTIONS["set_fact"],
                "parameters": {
                    "type": "object",
                    "properties": {
                        "key": {"type": "string", "description": "Short fact key, e.g. 'name', 'favorite_food'."},
                        "value": {"type": "string", "description": "The fact value."},
                    },
                    "required": ["key", "value"],
                },
            },
        },
    ]
