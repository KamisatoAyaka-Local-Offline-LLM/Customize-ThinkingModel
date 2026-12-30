# Ayaka Vtuber Interactivity — roadmap informed by moeru-ai/airi

> Reference project: [moeru-ai/airi](https://github.com/moeru-ai/airi) — an open-source
> self-hosted "AI VTuber / digital being" (~52k stars) that plays Minecraft and Factorio,
> chats over Discord/Telegram, and expresses itself through Live2D/VRM avatars.
> This document maps what airi does well onto Ayaka's existing architecture and
> lays out the concrete next features for **richer vtuber interaction**.

---

## 1. Where Ayaka stands today vs. airi

| Capability | airi | Ayaka today | Gap |
|---|---|---|---|
| 2D avatar | Live2D (renderer package, auto-blink, gaze, idle motion) | VTube Studio body: lipsync + 6 mood hotkeys; Tkinter avatar fallback | airi renders Live2D **directly** (no external app); Ayaka currently needs VTube Studio running |
| 3D avatar | VRM with animations, auto look-at | — | none yet |
| Speech out | multi-provider TTS incl. local Kokoro | edge-tts / pyttsx3 | local-only neural voice (GPT-SoVITS, Ayaka-trained) |
| Speech in | browser mic + VAD + STT | mic + energy-VAD + faster-whisper/vosk | comparable ✅ |
| Idle behavior | auto-blink, idle eye movement, idle motion | none — Ayaka only reacts when spoken to | **the biggest interaction gap** |
| Gaze / look-at | tracks the user / camera | none | — |
| Emotion → avatar | expressions | mood → 6 VTS hotkeys (serene/happy/melancholic/worried/excited/flustered) | comparable mechanism, needs richer mapping + smooth blends |
| Proactivity | — | — | neither has it; opportunity |
| Games | Minecraft/Factorio bots, co-play | `game.*` tools (press/click/screenshot) — generic | airi has game-specific *bots*; Ayaka has generic input |
| Memory | per-character LTM + sharing + approval cards | STM + LTM + facts + sleep consolidation | comparable core ✅ |
| Desktop presence | tamagotchi desktop stage | Tkinter avatar window | similar concept ✅ |

## 2. The five airi-inspired features that would most increase Ayaka's interactivity

### 2.1 Idle life (highest impact)
airi's avatars never sit still: auto-blink, gaze drift, idle body sway. Ayaka should
emit **autonomous expression events** when nothing is happening:

- `expression` events from an idle scheduler (blink every 2–6s, gaze drift, breathing sway)
- occasional ambient speech: small in-character musings ("今天天气真不错…") driven by
  a low-frequency timer + the LLM (cheap, once every few minutes, gated by mood/time)
- implementation: `IdleScheduler` in the core publishing to the same event bus — bodies
  need zero changes; VTS hotkey `AyakaIdle`, Live2D blink params

### 2.2 Look-at / gaze tracking
Map user attention to avatar gaze:

- v1: mouse-position → gaze target (free, no camera)
- v2: webcam face tracking → the avatar looks at *you* (OpenCV/mediapipe, offline)
- feeds VTS `faceTracker`-style params or Live2D `ParamAngleXY`

### 2.3 Direct Live2D rendering (drop the VTube Studio dependency)
airi's `stage-ui-live2d` renders Cubism models directly. For Ayaka:

- embed the official Cubism Web SDK (or `live2d-py` / pixi-live2d-display) behind the
  same `VTubeStudioBody` **interface** — a `Live2DBody` class
- full parameter control: not just 6 hotkeys but continuous params
  (eyebrow, eye-open, mouth-open, angle X/Y/Z, body sway) driven by mood + speech
- audio-driven lipsync (amplitude → mouth-open) instead of text-duration estimation

### 2.4 Proactive initiative
The companion initiates, not just responds:

- event sources that create perceptions without user input: idle timers, "user returned
  after N hours" (greeting from memory), calendar/time-of-day triggers, game-state
  changes noticed via `game.screenshot`
- each is just a `PerceptionEvent` with `type: system` — the core already processes
  these; only the *sources* need adding

### 2.5 Game-specific companions (airi's killer demo)
airi plays Minecraft *with* you. Ayaka equivalent:

- game-state reading → PerceptionEvent (she notices you died, celebrates your boss kill)
- voice co-play: her commentary via TTS while you play, driven by periodic screenshots
  through the vision pipeline
- Minecraft-specific first (richest APIs), via the existing `tools/` layer

## 3. Why the architecture is ready for this

Every feature above plugs into the existing two contracts:

1. **`PerceptionEvent` in** (2.4, 2.5) — idle timers, game states, webcam attention
2. **`ExpressionEvent` out** (2.1, 2.2, 2.3) — blinks, gaze, params, ambient speech

No core changes required; each feature is a new **body** or **gateway**, exactly the
pluggable design confirmed at the start. The MCP layer (17 tools) already lets external
stages (like an airi-style web stage) drive Ayaka remotely.

## 4. Suggested build order

1. IdleScheduler + blink/gaze params through VTS (days, no new deps)
2. Proactive perception sources (greetings, time triggers)
3. Mouse→gaze, then webcam gaze
4. Direct Live2D body (`Live2DBody`) with continuous params + audio lipsync
5. Minecraft companion (state reading + commentary loop)
6. Local Ayaka-voice TTS (GPT-SoVITS) — pairs with 4 for full offline vtuber
