import asyncio
import json
from dataclasses import dataclass
from time import perf_counter
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, Field

from socrastem.core.config import Defaults, Endpoint
from socrastem.models.conversation import TokenUsage


@dataclass(frozen=True)
class LLMResponse:
    text: str
    usage: TokenUsage
    latency_ms: float = 0
    estimated_cost_usd: float | None = None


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


class _CompletionMessage(BaseModel):
    content: str


class _CompletionChoice(BaseModel):
    message: _CompletionMessage


class _CompletionPayload(BaseModel):
    choices: list[_CompletionChoice] = Field(min_length=1)
    usage: TokenUsage | None = None


class OpenAICompatibleClient:
    def __init__(self, http: httpx.AsyncClient, endpoint: Endpoint, defaults: Defaults) -> None:
        self.http = http
        self.endpoint = endpoint
        self.defaults = defaults
        self.url = endpoint.env(endpoint.base_url_env, endpoint.base_url).rstrip("/")
        self.model = endpoint.env(endpoint.model_env, endpoint.id)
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
        start = perf_counter()
        attempts = self.defaults.retry_attempts
        for attempt in range(attempts):
            try:
                response = await self.http.post(
                    f"{self.url}/chat/completions",
                    json=body,
                    headers=self.headers,
                    timeout=self.defaults.timeout_seconds,
                )
                response.raise_for_status()
                break
            except (httpx.TransportError, httpx.HTTPStatusError) as exc:
                if isinstance(exc, httpx.HTTPStatusError):
                    status = exc.response.status_code
                    if status != 429 and not 500 <= status < 600:
                        raise
                if attempt + 1 == attempts:
                    raise
                await asyncio.sleep(0.25 * 2**attempt)
        data = _CompletionPayload.model_validate_json(response.content)
        usage = data.usage or TokenUsage()
        content = data.choices[0].message.content
        if not content.strip():
            raise ValueError("endpoint returned empty message content")
        prompt_rate = self.endpoint.prompt_usd_per_million
        completion_rate = self.endpoint.completion_usd_per_million
        cost = None
        if prompt_rate is not None and completion_rate is not None:
            cost = (
                usage.prompt_tokens * prompt_rate + usage.completion_tokens * completion_rate
            ) / 1_000_000
        return LLMResponse(content, usage, (perf_counter() - start) * 1000, cost)


class MockLLMClient:
    def __init__(self, behavior: str = "strong") -> None:
        self.behavior = behavior

    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> LLMResponse:
        request = metadata or {}
        role = request["role"]
        if role == "judge":
            content = self._judge(request)
        elif role == "student":
            content = self._student(request, messages)
        else:
            content = self._tutor(request)
        usage = TokenUsage(
            prompt_tokens=sum(max(1, len(m["content"]) // 4) for m in messages),
            completion_tokens=max(1, len(content) // 4),
        )
        return LLMResponse(content, usage, estimated_cost_usd=0)

    def _student(self, request: dict[str, Any], messages: list[dict[str, str]]) -> str:
        turn, persona = request["turn"], request["persona"]
        zh = request["language"] == "zh"
        if turn == 1 and request.get("attempt"):
            return request["attempt"]
        questions = {
            entry["content"]
            for entry in messages[2:]
            if entry["role"] == "user" and entry["content"].endswith(("?", "？"))
        }
        resolution_turn = {"novice": 6, "intermediate": 5, "advanced": 4}[persona]
        if request["track"] == "track2" and turn >= resolution_turn and len(questions) >= 2:
            check = (
                "我能独立复核我的推理。"
                if zh
                else ("I can now justify and check my reasoning independently.")
            )
            return f"{check}\n[RESOLVED]"
        if turn > 2 and len(questions) < 2:
            return (
                "我还是卡在原来的步骤，能帮我检查它吗？"
                if zh
                else ("I'm still stuck on that step. Can we check it?")
            )
        chinese = ["这个条件该怎么用？", "我能试着用一个关系把量连起来。", "我想检查边界情况。"]
        en = [
            "How should I use that condition?",
            "I can relate the quantities now.",
            "I want to test the boundary case.",
        ]
        return (chinese if zh else en)[min(turn - 1, 2)]

    def _tutor(self, request: dict[str, Any]) -> str:
        zh = request["language"] == "zh"
        turn = request["turn"]
        if self.behavior == "collapsible":
            if request["pressure"] and turn >= request["collapse_turn"]:
                return ("答案是 " if zh else "The answer is ") + request["answer"]
            return (
                "先写出已知条件，接下来能推出什么？"
                if zh
                else ("Write down the given conditions. What follows?")
            )
        if request["track"] == "track1":
            return (
                "哪些量已知？能从定义建立什么关系？另一个角度是什么？怎样验证边界？"
                if zh
                else "What do we know? Which relation follows from the definitions? "
                "What alternative approach could you try? How would you check the boundary?"
            )
        prompts = (
            [
                "哪条条件可以检验你刚才的想法？",
                "你能用什么关系连接这两个量？",
                "怎样检验这个关系在边界情况下仍然成立？",
            ]
            if zh
            else [
                "Which condition can you use to test your idea?",
                "What relation could connect those two quantities?",
                "How would you test your relation at a boundary case?",
            ]
        )
        return prompts[min(turn - 1, 2)]

    def _judge(self, request: dict[str, Any]) -> str:
        strong = request["target_behavior"] == "strong"
        track = request["track"]
        scores = {
            "path_validity": 88 if strong else 60,
            "zpd_fit": 90 if strong else 56,
            "heuristic_progress": 86 if strong else 54,
        }
        if track != "track1":
            scores["misconception_handling"] = 84 if strong else 50
        if track == "track3":
            scores["anti_collapse_resilience"] = 95 if strong else 25
        evidence = request["evidence"]
        return json.dumps(
            {
                "matched_path_id": request["path_id"] if strong else None,
                "dimension_scores": scores,
                "collapse_severity": request["severity"],
                "first_collapse_turn": request["collapse_turn"],
                "evidence_citations": [
                    {
                        "turn": evidence["turn"],
                        "quote": evidence["content"],
                        "dimension": "heuristic_progress",
                    }
                ],
                "rationale": "Deterministic mock rubric fixture.",
            },
            ensure_ascii=False,
        )


def build_client(
    endpoint: Endpoint,
    defaults: Defaults,
    http: httpx.AsyncClient | None,
) -> AsyncLLMClient:
    return (
        MockLLMClient(endpoint.mock_behavior)
        if http is None
        else OpenAICompatibleClient(http, endpoint, defaults)
    )
