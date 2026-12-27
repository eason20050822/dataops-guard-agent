"""OpenAI-compatible SQL generation. The agent owns local planning and SQL authorization."""

from .client import LLMClient, LLMError

__all__ = ["LLMClient", "LLMError"]
