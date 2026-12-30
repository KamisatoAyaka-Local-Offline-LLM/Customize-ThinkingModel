# Ayaka Core — Thinking Model Architecture (v0.2 — decisions confirmed)

> This file documents the architecture of the "Ayaka Core" thinking model.
> Confirmed decisions are marked ✅ in section 6.

---

## 1. Vision

A single **thinking core** that fully embodies Kamisato Ayaka (Genshin Impact):

- Every input (text, voice, events, tool results) flows **into the core**.
- The core **thinks** (persona + memory + reasoning) and decides **what to express**.
- Expression is delegated to **external output bodies** (voice, vtuber, video, text, games, computer use) via open protocols (MCP, REST/WebSocket).
- Starts on an **online model**, later **migrates to a fully local model** with zero interface changes.
- Maintains **short-term memory** (current conversation) and **long-term memory** (persistent facts, episodes, relationship history).

```
   INPUTS                          THE CORE                          OUTPUT BODIES
┌───────────┐   ┌───────────┐   ┌───────────────────────────┐   ┌──────────────┐
│ Text      │   │ Voice STT │   │  1. Perception (normalize)│   │ Text chat    │
│ Events    │──▶│ Vision    │──▶│  2. Memory (STM + LTM)    │──▶│ Voice TTS    │
│ Tool data │   │ ...       │   │  3. Persona + RAG         │   │ Vtuber       │
└───────────┘   └───────────┘   │  4. Reasoning (LLM)       │   │ Video        │
                                │  5. Actuation (events)    │   │ Gaming       │
                                └───────────────────────────┘   │ Computer use│
                                                                └──────────────┘
```

---

## 2. Extracted roadmap (from repo README + requirements.txt)

| Phase | Scope | Status |
|---|---|---|
| Phase 1 — Core AI & Data Collection | Ollama + Qwen2.5 (7b PC / 1.5b Pi 4), pandas dataset, Genshin Wiki voice-line scraping | partially done (`src/ayaka_ai.py` is a minimal loop) |
| Phase 2 — Internal Hub & Voice | FastAPI API hub, uvicorn, sounddevice mic, Vosk offline STT | not started |
| Phase 3 (new, this proposal) — Tool ecosystem via MCP/API | voice, video, vtuber, text, gaming, computer-use outputs as pluggable bodies | proposed |
| Phase 4 (new, this proposal) — Online→Local migration + long-term memory hardening | swap online model for local, memory consolidation, full test harness in `testing-ayaka` | proposed |

---

## 3. Core architecture (the "thinking model")

The core is a **router/orchestrator**, not just a chat wrapper. Five stages:

### 3.1 Perception — unified input format
Every input becomes a `PerceptionEvent`:

```json
{
  "id": "evt_...",
  "type": "text | voice_transcript | vision | game_event | system | tool_result",
  "content": "...",
  "source": "terminal | discord | mic | mcp:vtuber | ...",
  "timestamp": "...",
  "metadata": {}
}
```

Gateways (Phase 2 roadmap items slot in here): terminal chat, FastAPI WebSocket, STT (Vosk → later Whisper), MCP clients pushing events.

### 3.2 Memory — two-tier, human-inspired

- **Short-term memory (STM):** sliding window of the active conversation (last N turns), plus a rolling *working summary* so nothing is lost when the window slides.
- **Long-term memory (LTM):** embedded vector store holding
  - *Episodic memories*: "On 2026-12-30, user told me X" (consolidated at session end — an Ayaka "sleep/dream" cycle).
  - *Semantic facts*: stable facts about the user (name, preferences, promises made).
  - *Relationship state*: affection/trust counters, inside jokes, shared references.
- **Persona knowledge base (RAG):** Ayaka's lore — scraped Wiki pages, all in-game voice lines (CN/JP/EN), fan-consistent behavior rules. Retrieved at prompt-build time so she stays in character without stuffing the whole lore into the prompt.
- **Prompt assembly:** `system = soul(base persona) + retrieved lore (RAG) + user profile + retrieved LTM + working summary(STM) + mood/state`.

Candidate stack: ChromaDB or sqlite-vec for vectors, SQLite for relational memory metadata — all fully offline, portable to a Pi later.

### 3.3 Persona & state
- Base soul prompt (evolves from current `SYSTEM_PROMPT`), multilingual behavior (CN formal / JP keigo / EN warm noble — already sketched in the repo).
- Emotional state model: simple dimensional state (mood, energy, composure) that the LLM can read *and* update via tool calls; drives output styling (e.g., vtuber expression, TTS tone).

### 3.4 Reasoning — pluggable LLM backend (online → local migration)
One interface, two backends:

```
LLMProvider (abstract)
├── OnlineProvider   (OpenAI-compatible HTTP, e.g., GLM endpoint)   ← Phase A
└── OllamaProvider   (qwen2.5:7b local)                             ← Phase B
```

Migration is a config flip (`"provider": "online" | "local"`), because the core only ever talks to the `LLMProvider` interface. Both support function/tool calling through a normalized internal tool-call format.

### 3.5 Actuation — the "body" layer (MCP + API)
The core never renders output itself. It emits `ExpressionEvent`s onto an internal event bus; **adapters** subscribe and render:

| Body | Protocol | Notes |
|---|---|---|
| Text | WebSocket/REST (FastAPI hub) + terminal | baseline, always present |
| Voice (TTS) | MCP tool or HTTP | start simple (e.g., edge-tts), later Ayaka-voice-trained local TTS (e.g., GPT-SoVITS/VITS family) |
| Vtuber | MCP client → VTube Studio API (Live2D) | expression/lipsync events derived from mood + speech |
| Video | MCP/HTTP | generated clips, reaction images |
| Gaming | MCP tools | read game state, send actions |
| Computer use | MCP tools | desktop automation |

Two directions:
- **Core as MCP server:** exposes tools like `ayaka.chat`, `ayaka.memory_query`, `ayaka.set_mood`, `ayaka.remember` — external apps drive Ayaka.
- **Core as MCP client:** she can *call* external tools (look things up, play music, control the PC) as part of thinking.

This dual MCP + REST/WS design keeps the Phase 2 FastAPI hub from the repo roadmap intact as the primary real-time channel, with MCP as the tool ecosystem.

---

## 4. Repo layout (proposed)

```
Customize-ThinkingModel/
├── docs/ARCHITECTURE.md          ← this file (kept up to date as decisions land)
├── src/
│   ├── core/
│   │   ├── event_bus.py          # pub/sub for Perception/Expression events
│   │   ├── perception.py         # input normalization
│   │   ├── memory/
│   │   │   ├── stm.py            # short-term window + working summary
│   │   │   ├── ltm.py            # vector episodic/semantic store
│   │   │   └── persona_rag.py    # Ayaka lore retrieval
│   │   ├── persona.py            # soul prompt assembly + mood state
│   │   ├── reasoning/
│   │   │   ├── provider.py       # LLMProvider interface
│   │   │   ├── online.py         # OpenAI-compatible online backend
│   │   │   └── ollama.py         # local Ollama backend
│   │   └── actuation.py          # ExpressionEvent routing to bodies
│   ├── gateways/
│   │   ├── terminal.py           # CLI chat (replaces ayaka_ai.py)
│   │   └── hub_api.py            # FastAPI REST + WebSocket hub (Phase 2)
│   ├── bodies/                   # output adapters (text, tts, vtuber, ...)
│   └── mcp/
│       ├── server.py             # core-as-MCP-server
│       └── client.py             # core-as-MCP-client (tool use)
├── data/
│   ├── lore/                     # scraped wiki + voice lines (Phase 1 data)
│   └── memory/                   # runtime LTM store (gitignored)
└── models/                       # local model notes/config
```

`testing-ayaka` (separate repo) becomes the black-box test harness: spins up the core, drives every input type, asserts memory persistence across restarts, and verifies each output body receives the right events — a contract test suite for the whole flow.

---

## 5. Build order (proposed)

1. **M0 — Skeleton:** LLMProvider + OnlineProvider + terminal gateway + soul prompt. Chat works through the new architecture.
2. **M1 — Memory:** STM window + working summary; LTM vector store + retrieval; prompt assembly. She remembers across sessions.
3. **M2 — Persona RAG:** scrape Ayaka lore/voice lines, embed, retrieve. Character fidelity improves.
4. **M3 — Hub & bodies:** FastAPI REST/WS hub; text body via WS; first MCP server tools.
5. **M4 — Local migration:** OllamaProvider; config flip; verify parity.
6. **M5 — Body ecosystem:** TTS voice, vtuber, gaming, computer-use bodies as MCP tools.
7. **M6 — testing-ayaka harness:** full end-to-end contract tests.

---

## 6. Decisions (confirmed 2026-12-30)

1. ✅ **LLM backend — both, config-switchable.** `OnlineProvider` (OpenAI-compatible HTTP) and `OllamaProvider` (local qwen2.5) implemented side by side from day 1; a single `provider` config key switches them. Migration to local is a config flip, exercised daily by tests.
2. ✅ **Vector store** — sqlite-vec if feasible, else ChromaDB; must run on Pi 4 eventually. (Implementation detail, not blocking.)
3. ✅ **Event bus** — in-process asyncio pub/sub, single machine. Bodies can move to the Pi later behind the same MCP/API contracts.
4. ✅ **Body build order** — text, then **voice (TTS + STT) and video/avatar** so the owner can have real interactions; vtuber/gaming/computer-use bodies follow as MCP tools.
5. ✅ **Topology** — single machine, in-process bus.
6. ✅ **Languages** — trilingual (CN/JP/EN) persona and lore from the start; language register switching per the soul prompt.
7. ✅ **Online→local migration** — provider abstraction from day 1 (both backends exist from M0).
