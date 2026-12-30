# Project Ayaka: Offline AI Companion

A customize thinking model that embodies **Kamisato Ayaka** (Genshin Impact):
every input flows through one core — memory, persona, reasoning — and every
output is dispatched to external "bodies" (text, voice, avatar window, and
later vtuber/gaming/computer-use via MCP/API).

Architecture and roadmap: **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**

## Quick start

1. Install Ollama and pull a model:
   `ollama pull qwen2.5:7b` (PC) or `ollama pull qwen2.5:1.5b` (Pi 4)
2. Install dependencies: `pip install -r requirements.txt`
3. Run a mode (from repo root, `src` on the path):

```bash
python -m ayaka            # terminal chat (default)
python -m ayaka hub        # FastAPI hub only (REST + WebSocket on :8900)
python -m ayaka voice      # terminal chat + microphone input
python -m ayaka full       # hub + avatar window + voice in/out (everything)
```

The chat loop works with just Ollama; voice modes need `sounddevice` +
`faster-whisper` (or `vosk`) for input and `edge-tts` (or `pyttsx3`) for
output. Missing engines degrade silently.

### VTube Studio (vtuber output)

Enable in `ayaka_config.yaml` (`vtuber_enabled: true`, `vtuber_url:
ws://127.0.0.1:8001`) and run `python -m ayaka full` with VTube Studio
open. Ayaka drives the model's lips while speaking and triggers
expression hotkeys (`AyakaSerene`, `AyakaHappy`, …) on mood changes —
record those hotkeys in VTube Studio and name them accordingly.

### MCP server (external tools drive Ayaka)

Any MCP client (editor, desktop agent, custom tool) can drive the core:

```
command: python
args:    -m ayaka.mcp.server
```

Tools exposed: `ayaka.chat`, `ayaka.remember`, `ayaka.recall`,
`ayaka.set_fact`, `ayaka.health`, `ayaka.consolidate` — all running
the full pipeline (memory, persona RAG, mood) — plus the gaming and
computer-use capabilities (`game.*`, `computer.*`), 17 tools total.

### Using an online model first

Set environment variables (any OpenAI-compatible endpoint) and flip the
provider — no code changes:

```bash
set AYAKA_PROVIDER=online
set AYAKA_ONLINE_BASE_URL=https://open.bigmodel.cn/api/paas/v4
set AYAKA_ONLINE_API_KEY=your-key
set AYAKA_ONLINE_MODEL=glm-4-flash
python -m ayaka
```

Migrating online → local later is just `set AYAKA_PROVIDER=ollama`.

## What she can do

- **Trilingual persona** — CN (formal/elegant), JP (keigo), EN (warm noble)
- **Short-term memory** — sliding conversation window with a rolling
  working summary
- **Long-term memory** — she remembers you across restarts: episodic
  memories, semantic facts, consolidation at session end ("sleep")
- **Persona RAG** — lore retrieval keeps her in character
- **Memory tools** — the model itself calls remember/recall/set_fact
- **Bodies** — text, TTS voice, an interactive avatar window, VTube
  Studio vtuber output (lipsync + mood hotkeys); every output is an
  event any tool can subscribe to
- **MCP server** — external tools drive Ayaka over the Model Context
  Protocol (`python -m ayaka.mcp.server`)
- **Gaming + computer use** — Ayaka can check game windows, press keys,
  click, read/write the clipboard, and take screenshots while thinking;
  the same capabilities are exposed over MCP

## External API — take Ayaka anywhere

Full guide: **[docs/EXTERNAL_API.md](docs/EXTERNAL_API.md)** · example client: `examples/api_client.py`
Any app (bot, frontend, agent) talks to the hub over HTTP + WebSocket:
with optional API-key auth, turn ids, and a 'done' terminator on streams.

| Endpoint | Purpose |
|---|---|
| `POST /chat` | one-shot message → reply |
| `WS /ws` | streaming chat; pushes all expression events |
| `GET /health` | provider, memory, mood status |
| `GET /memories?query=` | inspect long-term memory |
| `POST /consolidate` | trigger the session "sleep" |
| `POST /remember`, `POST /set_fact`, `POST /reset` | memory/session control |

Enable auth with `AYAKA_HUB_API_KEYS="key1,key2"`; interactive docs at `/docs`.

## Testing

```bash
python -m pytest tests/ -q                          # 31 unit/pipeline tests
cd ../testing-ayaka
python ayaka_flow_test.py                           # 9-check hub/memory flow
python ayaka_mcp_test.py                            # 9-check MCP + vtuber flow
python ayaka_live_migration_test.py                 # 6-check live online->local migration
```

## Status

- Phase 1 (core AI + data): **core pipeline done**; wiki voice-line
  scraping still to run into `data/lore/`
- Phase 2 (hub + voice): **done** — FastAPI hub, TTS, STT, avatar
- Phase 3 (tool ecosystem via MCP): **done** — MCP server with 17 tools,
  VTube Studio vtuber body, video body, gaming + computer-use tools
  (Ayaka calls them herself while thinking)
- Phase 4 (local migration): **done & live-verified** — online
  (gemini-3.8-flash) → local (ollama qwen2.5) with memory persistence;
  run `python ayaka_live_migration_test.py` in testing-ayaka to re-verify
