from dataclasses import dataclass
from typing import Any, Protocol

from socrastem.models.conversation import TokenUsage


@dataclass(frozen=True)
class LLMResponse:
    text: str
    usage: TokenUsage
    latency_ms: float = 0
    estimated_cost_usd: float | None = None
    finish_reason: str | None = None


class AsyncLLMClient(Protocol):
    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> LLMResponse: ...
