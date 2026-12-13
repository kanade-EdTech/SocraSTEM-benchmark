from socrastem.core.config import Endpoint
from socrastem.llm.base import LLMResponse
from socrastem.llm.usage import estimate_cost, summarize_calls
from socrastem.models.conversation import TokenUsage


def test_explicit_zero_usage_and_missing_usage_are_distinct() -> None:
    endpoint = Endpoint(id="test", prompt_usd_per_million=1, completion_usd_per_million=2)
    assert estimate_cost(endpoint, TokenUsage(prompt_tokens=0, completion_tokens=0)) == 0
    assert estimate_cost(endpoint, TokenUsage(prompt_tokens=0)) is None
    assert estimate_cost(endpoint, None) is None


def test_metadata_aggregates_all_attempts_without_mutating_source() -> None:
    priced = LLMResponse("ok", TokenUsage(prompt_tokens=3), latency_ms=4, estimated_cost_usd=0.5)
    unknown = LLMResponse("retry", TokenUsage(completion_tokens=1), latency_ms=2)
    original = summarize_calls([priced], is_mock=True)
    combined = summarize_calls([unknown, priced], previous=original, is_mock=True)
    assert original.total_tokens == 3 and original.estimated_cost_usd == 0.5
    assert combined.timestamp == original.timestamp
    assert combined.total_tokens == 7 and combined.latency_ms == 10
    assert combined.estimated_cost_usd is None
    assert summarize_calls([priced], previous=combined, is_mock=True).estimated_cost_usd is None
