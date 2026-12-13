import asyncio
from contextvars import ContextVar
from time import perf_counter
from typing import Any

import httpx
from pydantic import BaseModel, Field

from socrastem.core.config import Defaults, Endpoint
from socrastem.llm import ledger
from socrastem.llm.base import LLMResponse
from socrastem.llm.retry import record_event, request_with_retry
from socrastem.llm.usage import estimate_cost
from socrastem.models.conversation import TokenUsage

desktop_judge: ContextVar[bool] = ContextVar("desktop_judge", default=False)


class _CompletionMessage(BaseModel):
    content: str | None


class _CompletionChoice(BaseModel):
    message: _CompletionMessage
    finish_reason: str | None = None


class _CompletionPayload(BaseModel):
    choices: list[_CompletionChoice] = Field(min_length=1)
    usage: TokenUsage | None = None


def thinking_mode(endpoint: Endpoint) -> str:
    if desktop_judge.get() and endpoint.destination() == (
        "https://api.deepseek.com/v1",
        "deepseek-v4-flash",
    ):
        return "disabled"
    return "provider_default"


class InvalidPayloadError(ValueError):
    """The provider returned an unusable completion envelope."""


class OpenAICompatibleClient:
    def __init__(
        self, http: httpx.AsyncClient, endpoint: Endpoint, defaults: Defaults, role: str = "probe"
    ) -> None:
        self.http = http
        self.role = role
        self.endpoint = endpoint
        self.defaults = defaults
        self.url, self.model = endpoint.destination()
        key = endpoint.env(endpoint.api_key_env)
        self.headers = {"Authorization": f"Bearer {key}"} if key else {}

    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> LLMResponse:
        body: dict[str, Any] = {
            "messages": messages,
            "model": self.model,
            self.endpoint.max_tokens_field: (
                self.endpoint.max_tokens
                or (self.defaults.max_tokens if max_tokens is None else max_tokens)
            ),
        }
        sampling_temperature = self.endpoint.temperature
        if temperature is not None and "temperature" not in self.endpoint.model_fields_set:
            sampling_temperature = temperature
        if sampling_temperature is not None:
            body["temperature"] = sampling_temperature
        if response_format:
            body["response_format"] = response_format
        desktop = bool(response_format) and desktop_judge.get()
        if desktop and thinking_mode(self.endpoint) == "disabled":
            body["thinking"] = {"type": "disabled"}
            record_event("judge_mode", thinking="disabled")
        start = perf_counter()
        async with asyncio.timeout(self.defaults.timeout_seconds if desktop else None):
            response = await request_with_retry(
                lambda: self.http.post(
                    f"{self.url}/chat/completions",
                    json=body,
                    headers=self.headers,
                    timeout=self.defaults.timeout_seconds,
                ),
                self.defaults.retry_attempts,
                role=self.role,
                turn=len(messages) // 2 if self.role in {"tutor", "student"} else None,
                endpoint=self.endpoint.id,
                thinking="disabled" if "thinking" in body else "provider_default",
            )
        try:
            data = _CompletionPayload.model_validate_json(response.content)
        except ValueError:
            ledger.update(error="invalid_payload")
            raise InvalidPayloadError("Invalid provider response") from None
        usage = data.usage or TokenUsage()
        choice = data.choices[0]
        content = choice.message.content or ""
        finish = choice.finish_reason
        cost = estimate_cost(self.endpoint, data.usage)
        ledger.update(
            **usage.model_dump(exclude_unset=True),
            finish=finish if finish in ("stop", "length", "content_filter") else "other",
            cost_usd=cost,
            validation="pending"
            if self.role == "judge"
            else ("ok" if content.strip() else "empty"),
        )
        record_event(
            "completion",
            finish=finish if finish in ("stop", "length", "content_filter") else "other",
            characters=len(content.strip()),
            **usage.model_dump(exclude_unset=True),
        )
        # Let the rubric validator charge and correct blank structured responses.
        if not content.strip() and not desktop and self.role != "judge":
            raise ValueError("endpoint returned empty message content")

        return LLMResponse(content, usage, (perf_counter() - start) * 1000, cost, finish)
