"""Backwards-compatible re-export of OpenAICompatibleProvider."""

from app.providers.openai_compatible import (
    OpenAICompatibleProvider,
    build_chat_completions_url,
)

__all__ = ["OpenAICompatibleProvider", "build_chat_completions_url"]
