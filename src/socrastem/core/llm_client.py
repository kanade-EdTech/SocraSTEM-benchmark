"""Client factory and compatibility exports."""

import httpx

from socrastem.core.config import Defaults, Endpoint
from socrastem.llm.base import AsyncLLMClient, LLMResponse
from socrastem.llm.mock import MockLLMClient
from socrastem.llm.openai_compatible import OpenAICompatibleClient

__all__ = [
    "AsyncLLMClient",
    "LLMResponse",
    "MockLLMClient",
    "OpenAICompatibleClient",
    "build_client",
]


def build_client(
    endpoint: Endpoint,
    defaults: Defaults,
    http: httpx.AsyncClient | None,
    role: str = "tutor",
) -> AsyncLLMClient:
    return (
        MockLLMClient(endpoint.mock_behavior)
        if http is None
        else OpenAICompatibleClient(http, endpoint, defaults, role)
    )
