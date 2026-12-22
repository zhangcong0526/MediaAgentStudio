from __future__ import annotations

from typing import Protocol


class LLMAdapter(Protocol):
    async def generate_text(self, system_prompt: str, user_prompt: str) -> str: ...
