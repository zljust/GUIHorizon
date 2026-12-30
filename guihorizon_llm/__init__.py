"""Local model backends for single-screenshot action prediction."""

from .local_api import LocalAPIPredictor
from .qwen import QwenPredictor

__all__ = ["LocalAPIPredictor", "QwenPredictor"]
