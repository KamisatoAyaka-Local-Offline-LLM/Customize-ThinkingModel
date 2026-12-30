# Ayaka Latency — making her feel instant

Perceived latency is **time to first output**, not total completion. A reply
that starts appearing in 1 s and finishes in 3 s *feels* instant; a reply that
appears fully after 4 s feels slow. Everything here optimizes the first token.

## Measured numbers (this machine, 2026-12-30)

| Path | Time to first output | Total (short reply) |
|---|---|---|
| Blocking, gemini-3.8-flash | — | 3.8–5.2 s |
| **Streaming, gemini-3.1-flash-lite** | **1.3–1.9 s** | ~2.2 s |
| Blocking, local qwen2.5:1.5b | — | ~1.7 s |
| **Streaming, local qwen2.5:1.5b (warm)** | **0.55–1.0 s** | ~1.7 s |
| Local, cold model load | 1.6+ s | — (fixed: preload at start) |

Non-bottlenecks (measured): persona/RAG/LTM prompt build ≈ 1–2 ms; tool
specs (14 tools) ≈ 0 ms, no TTFT penalty on Ollama; event bus dispatch ≈ 10 ms.

## What makes it fast

1. **Token streaming end-to-end** (`config.streaming: true`, default).
   `provider.chat_stream()` yields text deltas; the core publishes
   `text_delta` events per token (with the turn id); the hub forwards them:
   - WebSocket: every `text_delta` frame arrives as she "types"
   - `POST /chat/stream`: SSE — `data: {"kind": "text_delta", ...}` frames
     until `done`
2. **Model choice** — the biggest single lever:
   - online: `gemini-3.1-flash-lite` TTFT is **4–6× faster** than
     `gemini-3.8-flash` (0.7–1.9 s vs 4–6 s measured). Use flash-lite for
     chat; keep big models for deep reasoning if ever needed.
   - local: qwen2.5:1.5b is the sweet spot on CPU; 0.5b was *slower* in
     practice (degenerate output, more tokens).
3. **Ollama keep-alive + preload** — `ollama_keep_alive: "30m"` keeps the
   model resident, and the core sends a 1-token warm-up ping at startup,
   so the *first* message after boot isn't paying the ~1.1 s load cost.

## Streaming event contract

```
{"kind": "text_delta", "turn": "turn_x", "content": "…token…"}   ← many
{"kind": "text",       "turn": "turn_x", "content": "…full…"}
{"kind": "speech",     "turn": "turn_x", ...}
{"kind": "expression", "turn": "turn_x", ...}
{"kind": "done",       "turn": "turn_x", ...}
```

Render each `text_delta` as it arrives (append to the subtitle/typewriter
view); `speech`/`expression`/`done` are the terminal semantic events.

## Further reduction ideas (not yet implemented)

- **First-sentence TTS**: start speaking the first sentence while the rest
  still streams (~halves perceived voice latency)
- **Local embedder swap**: fastembed models load lazily; pre-warm at start
- **Speculative greeting**: on `user is typing` signal, pre-build the prompt
  (RAG+LTM recall) before the message completes — saves ~100 ms only; not
  worth complexity at current numbers
- **p95 targets**: < 1 s online TTFT with a regional endpoint; < 400 ms local
  with a GPU-hosted model

## Re-verify

```bash
cd ../testing-ayaka
python ayaka_latency_test.py    # 7 checks: streaming contract + live TTFT
```
