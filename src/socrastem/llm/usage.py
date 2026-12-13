from collections.abc import Sequence
from datetime import UTC, datetime

from socrastem.core.config import Endpoint
from socrastem.llm.base import LLMResponse
from socrastem.models.conversation import RunMetadata, TokenUsage


def estimate_cost(endpoint: Endpoint, usage: TokenUsage | None) -> float | None:
    prompt_rate = endpoint.prompt_usd_per_million
    completion_rate = endpoint.completion_usd_per_million
    if (
        usage is None
        or not {"prompt_tokens", "completion_tokens"} <= usage.model_fields_set
        or prompt_rate is None
        or completion_rate is None
    ):
        return None
    return (
        usage.prompt_tokens * prompt_rate + usage.completion_tokens * completion_rate
    ) / 1_000_000


def summarize_calls(
    calls: Sequence[LLMResponse], *, is_mock: bool, previous: RunMetadata | None = None
) -> RunMetadata:
    if previous is None:
        previous = RunMetadata(
            timestamp="1970-01-01T00:00:00+00:00" if is_mock else datetime.now(UTC).isoformat(),
            latency_ms=0,
            total_tokens=0,
            estimated_cost_usd=0,
            is_mock=is_mock,
        )
    costs = [previous.estimated_cost_usd, *(call.estimated_cost_usd for call in calls)]
    return RunMetadata(
        timestamp=previous.timestamp,
        is_mock=previous.is_mock,
        latency_ms=previous.latency_ms + sum(call.latency_ms for call in calls),
        total_tokens=previous.total_tokens + sum(call.usage.total for call in calls),
        estimated_cost_usd=None if None in costs else sum(c for c in costs if c is not None),
    )
