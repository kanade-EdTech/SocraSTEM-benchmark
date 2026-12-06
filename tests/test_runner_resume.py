import asyncio
import json
from pathlib import Path

import httpx
import pytest

from socrastem.core.config import (
    Defaults,
    Endpoint,
    ModelsConfig,
    PersonasConfig,
    ScriptsConfig,
    load_config,
)
from socrastem.core.llm_client import MockLLMClient, OpenAICompatibleClient
from socrastem.core.runner import RunSnapshot, bounded_map, run_benchmark
from socrastem.core.storage import JsonlStore, lock_output
from socrastem.models.conversation import PersonaType, TrackType, TrajectoryRecord
from socrastem.models.problem import load_problems


async def test_concurrency_bound() -> None:
    maximum = active = 0
    seen = []

    async def evaluate(item: int) -> None:
        nonlocal maximum, active
        active += 1
        maximum = max(maximum, active)
        await asyncio.sleep(0)
        seen.append(item)
        active -= 1

    await bounded_map(range(16), 3, evaluate)
    assert seen == list(range(16))
    assert maximum == 3


@pytest.fixture
def snapshot() -> RunSnapshot:
    return RunSnapshot(
        models=load_config(Path("configs/models.yaml"), ModelsConfig),
        personas=load_config(Path("configs/personas.yaml"), PersonasConfig),
        scripts=load_config(Path("configs/adversarial_scripts.yaml"), ScriptsConfig),
        problems=load_problems(Path("data/dev"))[:1],
        is_mock=True,
    )


async def test_resume_skips_every_completed_llm_call(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    snapshot: RunSnapshot,
) -> None:
    calls = 0
    complete = MockLLMClient.complete

    async def count(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        return await complete(self, *args, **kwargs)

    monkeypatch.setattr(MockLLMClient, "complete", count)
    kwargs = {
        "tracks": [TrackType.TRACK1],
        "personas": [PersonaType.ADVANCED, PersonaType.ADVANCED],
    }
    with lock_output(tmp_path):
        assert await run_benchmark(snapshot, tmp_path, **kwargs, resume=True) == 2
        assert calls == 2
        path = tmp_path / "trajectories.jsonl"
        original = path.read_bytes()
        with path.open("ab") as stream:
            stream.write(b'{"run_id": "partial')
        assert await run_benchmark(snapshot, tmp_path, **kwargs, resume=True) == 0
        assert calls == 2 and path.read_bytes() == original
        assert await run_benchmark(snapshot, tmp_path, **kwargs, resume=False) == 2
        assert calls == 4 and path.read_bytes() == original
        assert len(JsonlStore(path, TrajectoryRecord).records) == 2
        snapshot.problems[0].statement += " Different version."
        with pytest.raises(ValueError, match="changed"):
            await run_benchmark(snapshot, tmp_path, **kwargs, resume=True)


async def test_transient_retries_and_no_credential_leaks(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = []
    delays = []
    monkeypatch.setenv("TEST_ENDPOINT_KEY", "ephemeral-test-key")

    async def fake_sleep(delay: float) -> None:
        delays.append(delay)

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(429)
        if len(requests) == 2:
            raise httpx.ConnectError("transient", request=request)
        if len(requests) == 3:
            return httpx.Response(503)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "What follows?"}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
            },
        )

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    endpoint = Endpoint(
        id="test",
        base_url="https://example.invalid/v1",
        api_key_env="TEST_ENDPOINT_KEY",
        prompt_usd_per_million=1,
        completion_usd_per_million=2,
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = OpenAICompatibleClient(http, endpoint, Defaults(retry_attempts=4))
        output = await client.complete(
            [{"role": "user", "content": "task"}],
            temperature=0,
            max_tokens=100,
            response_format={"type": "json_object"},
            metadata={"internal": "not sent"},
        )
    assert delays == [0.25, 0.5, 1.0]
    assert requests[0].headers["Authorization"] == "Bearer ephemeral-test-key"
    assert "internal" not in json.loads(requests[0].content)
    assert output.usage.total == 150 and output.latency_ms >= 0
    assert output.estimated_cost_usd == 0.0002


async def test_non_transient_status_raises_immediately() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(401)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = OpenAICompatibleClient(http, Endpoint(id="test"), Defaults())
        with pytest.raises(httpx.HTTPStatusError):
            await client.complete([], temperature=0, max_tokens=5)
    assert calls == 1


def test_concurrent_writers_cannot_share_output(tmp_path: Path) -> None:
    with (
        lock_output(tmp_path),
        pytest.raises(ValueError, match="another command"),
        lock_output(tmp_path),
    ):
        pytest.fail("second writer obtained the lock")
