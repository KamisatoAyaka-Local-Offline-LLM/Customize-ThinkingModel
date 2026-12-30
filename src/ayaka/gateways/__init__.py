"""Gateways: input channels that turn external stimuli into PerceptionEvents."""

from .terminal import run_terminal
from .hub_api import create_app, run_hub

__all__ = ["run_terminal", "create_app", "run_hub"]
