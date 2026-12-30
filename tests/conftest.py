import os
import sys
from pathlib import Path

import pytest

# make src/ importable regardless of where pytest runs from
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ayaka.config import Config
from ayaka.reasoning.provider import LLMResponse, MockProvider, ToolCall


@pytest.fixture()
def tmp_config(tmp_path) -> Config:
    return Config(
        provider="mock",
        data_dir=str(tmp_path / "data"),
        stm_window=4,
        ltm_top_k=3,
        tts_enabled=False,
        stt_enabled=False,
        avatar_enabled=False,
    )
