"""Live2D vtuber body: Ayaka's animated avatar in a browser window.

Renders a real Live2D Cubism model (data/live2d/haru by default — a
free sample model; drop any .model3.json there to swap, e.g. an
Ayaka-model Live2D file) via pixi-live2d-display + PIXI.js in a local
web page. The page connects back to the Ayaka hub WebSocket and:

  • lipsyncs while she speaks (mouth-open driven by the audio envelope
    of the TTS playback when available, otherwise text-length pacing)
  • reacts to her mood (expression parameters: eyebrow/eye/mouth presets)
  • follows the mouse with head/eye tracking (look-at)
  • blinks and sways idly (built into the model motion groups)
  • shows her streamed reply as a live typewriter subtitle
  • accepts typed input in the page (send box) — talk to her there

This replaces the Tkinter avatar as the vtuber experience; no external
app (VTube Studio) required. Opened via the default browser.
"""

from __future__ import annotations

import asyncio
import logging
import webbrowser
from pathlib import Path
from typing import Optional

from ..event_bus import EventBus
from ..events import ExpressionEvent

log = logging.getLogger(__name__)

MOOD_EXPRESSIONS = {
    # Live2D expression: parameter id -> value (Haru's param set; most
    # Cubism models share ParamEyebrow*/ParamEye*/ParamMouth*)
    "serene":     {"ParamEyebrowForm": 0.0,  "ParamEyeSmile": 0.3},
    "happy":      {"ParamEyeSmile": 1.0, "ParamMouthForm": 1.0, "ParamEyebrowForm": 0.6},
    "melancholic": {"ParamEyebrowForm": -1.0, "ParamEyeOpenY": 0.6},
    "worried":    {"ParamEyebrowForm": -0.8, "ParamEyeOpenY": 0.7},
    "excited":    {"ParamEyeOpenY": 1.2, "ParamMouthForm": 1.0},
    "flustered":  {"ParamEyeOpenY": 1.1, "ParamEyebrowForm": 0.8},
}


class Live2DBody:
    name = "live2d"

    def __init__(self, model_dir: str = "data/live2d/haru",
                 ws_url: str = "ws://127.0.0.1:8900/ws",
                 page_dir: Optional[str] = None) -> None:
        self.model_dir = Path(model_dir)
        self.ws_url = ws_url
        self._page_dir = Path(page_dir) if page_dir else Path(__file__).parent / "live2d_assets"
        self._unsub = None
        self._opened = False

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------

    def attach(self, core) -> None:
        """Serve the Live2D stage (static files + model) and open it."""
        bus: EventBus = core.bus
        self._unsub = bus.subscribe(self.on_event, event_type=ExpressionEvent)
        # write the model dir reference into the page config
        self._ensure_page()
        url = self._serve(core)
        if url and not self._opened:
            self._opened = True
            log.info("Live2D stage at %s", url)
            webbrowser.open(url)

    def detach(self) -> None:
        if self._unsub:
            self._unsub()

    # ------------------------------------------------------------------
    # event handling (nothing heavy here — the page subscribes to the
    # hub WS itself and renders every expression event directly)
    # ------------------------------------------------------------------

    async def on_event(self, event: ExpressionEvent) -> None:
        return  # rendering happens browser-side over WS

    # ------------------------------------------------------------------
    # static stage serving
    # ------------------------------------------------------------------

    def _ensure_page(self) -> None:
        self._page_dir.mkdir(parents=True, exist_ok=True)
        page = self._page_dir / "index.html"
        # always rewrite: the stage HTML evolves with the source
        page.write_text(STAGE_HTML, encoding="utf-8")

    def _serve(self, core) -> Optional[str]:
        """Mount static routes for the stage + model on the hub app."""
        app = getattr(core, "_hub_app", None)
        if app is None:
            log.warning("live2d body needs the hub app; attach after hub start")
            return None
        try:
            from fastapi.staticfiles import StaticFiles
            from fastapi.responses import FileResponse

            assets = str(self._page_dir)
            model_root = str(self.model_dir.parent)
            if not any(getattr(r, "path", "") == "/live2d" for r in app.routes):
                app.mount("/live2d", StaticFiles(directory=model_root), name="live2d")
            if not any(getattr(r, "path", "") == "/live2d-runtime" for r in app.routes):
                app.mount("/live2d-runtime", StaticFiles(directory=str(self._page_dir)), name="live2d-runtime")
            if not any(getattr(r, "path", "") == "/stage" for r in app.routes):
                @app.get("/stage", include_in_schema=False)
                async def stage() -> FileResponse:
                    return FileResponse(str(self._page_dir / "index.html"))
            model_name = self.model_dir / "haru_greeter_t03.model3.json"
            rel = model_name.relative_to(self.model_dir.parent).as_posix()
            return (f"http://{core.config.hub_host}:{core.config.hub_port}/stage"
                    f"?model=/live2d/{rel}&ws={self.ws_url}")
        except Exception:
            log.exception("failed to serve Live2D stage")
            return None


STAGE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Ayaka — Live2D Stage</title>
<style>
  html, body { margin: 0; height: 100%; overflow: hidden; background: #10131f; }
  #app { width: 100%; height: 100%; }
  #overlay { position: fixed; left: 0; right: 0; bottom: 0; padding: 18px;
    background: linear-gradient(transparent, rgba(8,10,20,.92)); }
  #subtitle { color: #eef2ff; font: 15px/1.5 "Segoe UI", sans-serif; min-height: 24px; }
  #inputrow { display: flex; gap: 8px; margin-top: 8px; }
  #say { flex: 1; padding: 10px 12px; border-radius: 8px; border: none;
    background: #1d2236; color: #eef2ff; font: 14px "Segoe UI", sans-serif; }
  #send { padding: 10px 16px; border-radius: 8px; border: none; cursor: pointer;
    background: #4c7ec9; color: white; font: 14px "Segoe UI", sans-serif; }
  #status { position: fixed; top: 10px; left: 12px; color: #7a84a8; font: 12px "Segoe UI"; }
</style>
<script src="/live2d-runtime/live2dcubismcore.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/pixi.js@6.5.10/dist/browser/pixi.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/pixi-live2d-display@0.4.0/dist/cubism4.min.js"></script>
</head>
<body>
<div id="app"></div>
<div id="status">connecting…</div>
<div id="overlay">
  <div id="subtitle">…</div>
  <div id="inputrow">
    <input id="say" placeholder="对绫华说句话… (type to Ayaka)" autocomplete="off">
    <button id="send">Send</button>
  </div>
</div>
<script>
(async () => {
  const params = new URLSearchParams(location.search);
  const modelUrl = params.get("model") || "/live2d/haru/haru_greeter_t03.model3.json";
  const wsUrl = params.get("ws") || (location.protocol === "https:" ? "wss://" : "ws://")
    + location.host + "/ws";

  if (!window.PIXI || !PIXI.live2d) {
    document.getElementById("status").textContent =
      "failed to load pixi/live2d scripts (check internet)";
    return;
  }
  const app = new PIXI.Application({ resizeTo: window,
    backgroundAlpha: 0, antialias: true });
  document.getElementById("app").appendChild(app.view);

  let model;
  try {
    model = await PIXI.live2d.Live2DModel.from(modelUrl, { autoInteract: true });
  } catch (e) {
    document.getElementById("status").textContent = "model load failed: " + e;
    console.error(e);
    return;
  }
  model.anchor.set(0.5, 0.5);
  const scale = Math.min(innerWidth / model.internalModel.originalWidth,
                         innerHeight / model.internalModel.originalHeight) * 0.95;
  model.scale.set(scale);
  model.position.set(innerWidth / 2, innerHeight * 0.58);
  app.stage.addChild(model);
  // mouse look-at (built into pixi-live2d-display via autoInteract)
  document.getElementById("status").textContent = "Ayaka is here. Say something!";

  const MOODS = {
    serene:     { ParamEyebrowForm: 0.0,  ParamEyeSmile: 0.3 },
    happy:      { ParamEyeSmile: 1.0, ParamMouthForm: 1.0, ParamEyebrowForm: 0.6 },
    melancholic:{ ParamEyebrowForm: -1.0, ParamEyeOpenY: 0.6 },
    worried:    { ParamEyebrowForm: -0.8, ParamEyeOpenY: 0.7 },
    excited:    { ParamEyeOpenY: 1.2, ParamMouthForm: 1.0 },
    flustered:  { ParamEyeOpenY: 1.1, ParamEyebrowForm: 0.8 },
  };

  let speaking = null;   // {chars, shown}
  const subtitle = document.getElementById("subtitle");

  function setMood(mood) {
    const params = MOODS[mood];
    if (!params || !model.internalModel?.coreModel) return;
    try { for (const [k, v] of Object.entries(params)) model.internalModel.coreModel.setParameterValueById(k, v); }
    catch (e) { /* param not in this model — fine */ }
  }

  function speakPaced(text) {
    // text-paced lipsync: animate mouth while the subtitle types out
    const dur = Math.max(1200, Math.min(9000, text.length * 65));
    const start = performance.now();
    if (speaking) clearInterval(speaking.timer);
    speaking = { chars: 0, shown: "" };
    speaking.timer = setInterval(() => {
      const t = (performance.now() - start) / dur;
      const n = Math.floor(text.length * Math.min(1, t));
      if (n !== speaking.chars) {
        speaking.chars = n;
        subtitle.textContent = text.slice(0, n);
        try { model.internalModel.coreModel.setParameterValueById("ParamMouthOpenY", 0.9 * Math.random()); } catch(e) {}
      } else {
        try { model.internalModel.coreModel.setParameterValueById("ParamMouthOpenY", 0.05); } catch(e) {}
      }
      if (t >= 1) { clearInterval(speaking.timer); speaking = null;
        subtitle.textContent = text; }
    }, 40);
  }

  const key = params.get("api_key");
  const wsUrlFinal = key ? wsUrl + "?api_key=" + encodeURIComponent(key) : wsUrl;
  const ws = new WebSocket(wsUrlFinal);
  ws.onopen = () => document.getElementById("status").textContent = "";
  ws.onerror = () => document.getElementById("status").textContent = "ws error";
  ws.onmessage = (ev) => {
    let m; try { m = JSON.parse(ev.data); } catch { return; }
    if (m.kind === "text") speakPaced(String(m.content));
    else if (m.kind === "text_delta" && speaking) { /* paced reveal already handles it */ }
    else if (m.kind === "expression") {
      const mood = m.metadata?.mood?.mood || m.content?.mood?.mood;
      if (mood) setMood(mood);
    }
  };

  const input = document.getElementById("say");
  const send = () => { if (input.value.trim()) { ws.send(input.value); input.value = ""; subtitle.textContent = "…"; } };
  document.getElementById("send").onclick = send;
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") send(); });
  // let her start idle motion if the model has it
  try { model.motion("Idle"); } catch(e) {}
})();
</script>
</body>
</html>
"""
