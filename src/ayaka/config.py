"""Configuration loading for Ayaka Core.

Config resolution order (later wins):
1. Built-in defaults below.
2. YAML config file (path from AYAKA_CONFIG env var, or ./ayaka_config.yaml).
3. Environment variables: AYAKA_PROVIDER, AYAKA_MODEL,
   AYAKA_ONLINE_BASE_URL, AYAKA_ONLINE_API_KEY,
   AYAKA_OLLAMA_HOST, AYAKA_OLLAMA_MODEL,
   AYAKA_DATA_DIR.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict


@dataclass
class Config:
    # --- reasoning backend ---
    provider: str = "ollama"  # "ollama" | "online"
    # Online (OpenAI-compatible) backend
    online_base_url: str = "https://open.bigmodel.cn/api/paas/v4"
    online_api_key: str = ""
    online_model: str = "glm-4-flash"
    # Local Ollama backend
    ollama_host: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5:7b"
    ollama_keep_alive: str = "30m"   # keep model resident -> no cold-load latency

    # --- memory ---
    data_dir: str = "data"
    stm_window: int = 20          # max turns kept verbatim in short-term memory
    ltm_top_k: int = 5            # long-term memories retrieved per prompt build
    embedding_dim: int = 1024     # local embedding vector size

    # --- persona ---
    languages: tuple = ("en", "zh", "ja")

    # --- bodies ---
    tts_enabled: bool = True
    tts_engine: str = "auto"      # "auto" | "edge" | "piper" | "none"
    stt_enabled: bool = True
    stt_engine: str = "auto"      # "auto" | "vosk" | "whisper" | "none"
    avatar_enabled: bool = True   # video/avatar body (Tkinter live2d-lite)
    avatar_style: str = "auto"
    vtuber_enabled: bool = False  # VTube Studio body (ws://127.0.0.1:8001)
    vtuber_url: str = "ws://127.0.0.1:8001"

    # --- external tools available to the reasoning loop ---
    enable_game_tools: bool = True        # game.press/click/screenshot...
    enable_computer_tools: bool = True    # computer.type/key/click/...
    video_enabled: bool = False           # render speech events to mp4 clips

    # --- hub ---
    hub_host: str = "127.0.0.1"
    hub_port: int = 8900
    hub_api_keys: str = ""      # comma-separated; empty = no auth (local use)

    # --- misc ---
    log_level: str = "INFO"

    # --- latency ---
    streaming: bool = True           # token-level streaming end-to-end

    # runtime-derived, not user-facing config
    _source: str = "defaults"

    @property
    def memory_dir(self) -> Path:
        return Path(self.data_dir) / "memory"

    def to_dict(self) -> Dict[str, Any]:
        d = self.__dict__.copy()
        d.pop("_source", None)
        return d

    def update(self, values: Dict[str, Any]) -> None:
        for k, v in values.items():
            if k.startswith("_") or not hasattr(self, k):
                continue
            current = getattr(self, k)
            if isinstance(current, tuple) and isinstance(v, list):
                v = tuple(v)
            setattr(self, k, v)


DEFAULTS = Config()


def load_config(path: str | None = None) -> Config:
    cfg = Config()

    # .env file (simple KEY=VALUE lines; gitignored, holds secrets)
    env_file = Path(".env")
    if env_file.exists():
        try:
            for line in env_file.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                os.environ.setdefault(key.strip(), value.strip())
        except Exception:
            pass

    # YAML file
    yaml_path = (
        Path(path)
        if path
        else Path(os.environ.get("AYAKA_CONFIG", "ayaka_config.yaml"))
    )
    if yaml_path.exists():
        try:
            import yaml  # optional dependency

            with open(yaml_path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
            cfg.update(data)
            cfg._source = str(yaml_path)
        except ImportError:
            pass

    # Environment variables override
    env_map = {
        "AYAKA_PROVIDER": "provider",
        "AYAKA_MODEL": ("ollama_model", "online_model"),
        "AYAKA_ONLINE_BASE_URL": "online_base_url",
        "AYAKA_ONLINE_API_KEY": "online_api_key",
        "AYAKA_ONLINE_MODEL": "online_model",
        "AYAKA_OLLAMA_HOST": "ollama_host",
        "AYAKA_OLLAMA_MODEL": "ollama_model",
        "AYAKA_OLLAMA_KEEP_ALIVE": "ollama_keep_alive",
        "AYAKA_DATA_DIR": "data_dir",
        "AYAKA_HUB_HOST": "hub_host",
        "AYAKA_HUB_PORT": ("hub_port", int),
        "AYAKA_HUB_API_KEYS": "hub_api_keys",
    }
    for env_key, target in env_map.items():
        if env_key not in os.environ:
            continue
        raw = os.environ[env_key]
        if isinstance(target, tuple) and target and isinstance(target[1], type):
            field_name, cast = target
            try:
                setattr(cfg, field_name, cast(raw))
            except (TypeError, ValueError):
                pass
        elif isinstance(target, tuple):
            # applies to both fields (e.g. AYAKA_MODEL sets whichever is active)
            for field_name in target:
                if hasattr(cfg, field_name):
                    setattr(cfg, field_name, raw)
        else:
            setattr(cfg, target, raw)

    return cfg
