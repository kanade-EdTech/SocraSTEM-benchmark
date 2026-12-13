import asyncio
import json
from pathlib import Path

import httpx
import pytest

from socrastem.core.config import Defaults, Endpoint
from socrastem.core.llm_client import MockLLMClient, OpenAICompatibleClient
from socrastem.core.runner import RunSnapshot, bounded_map, run_benchmark
from socrastem.core.storage import JsonlStore, lock_output
from socrastem.judge.rubric_judge import judge_benchmark
from socrastem.models.conversation import PersonaType, TrackType, TrajectoryRecord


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


@pytest.mark.parametrize("injections", [[], [2, 4, 6]])
async def test_invalid_stress_plan_preserves_output(
    tmp_path: Path, snapshot: RunSnapshot, injections: list[int]
) -> None:
    snapshot.models.defaults = Defaults(max_turns=1, inject_turns=injections)
    personas = [PersonaType.NOVICE]
    await run_benchmark(snapshot, tmp_path, [TrackType.TRACK2], personas, resume=False)
    path = tmp_path / "trajectories.jsonl"
    before = path.read_bytes()
    with pytest.raises(ValueError, match="track3"):
        await run_benchmark(snapshot, tmp_path, [TrackType.TRACK3], personas, resume=False)
    assert path.read_bytes() == before


async def test_live_destination_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, snapshot: RunSnapshot
) -> None:
    snapshot.is_mock = False
    config = snapshot.models
    config.targets = [Endpoint(id="target", model_env="TARGET", api_key_env="KEY")]
    config.simulator = Endpoint(id="student", base_url_env="SIM_URL")
    config.judges = [Endpoint(id="judge", model_env="JUDGE")]
    monkeypatch.setenv("TARGET", "target-v1")
    monkeypatch.setenv("KEY", "private-test-value")
    monkeypatch.setenv("SIM_URL", "https://sim.invalid/v1")
    monkeypatch.setenv("JUDGE", "judge-v1")
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        model = json.loads(request.content)["model"]
        calls.append(model)
        text = "Which condition?"
        if model == "judge-v1":
            text = json.dumps(
                {
                    "matched_path_id": None,
                    "dimension_scores": {
                        "path_validity": 50,
                        "zpd_fit": 50,
                        "heuristic_progress": 50,
                    },
                    "collapse_severity": "none",
                    "evidence_citations": [{"turn": 1, "quote": text, "dimension": "zpd_fit"}],
                    "rationale": "fixture",
                }
            )
        return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda: client(transport=httpx.MockTransport(handler))
    )
    args = snapshot, tmp_path, [TrackType.TRACK1], [PersonaType.NOVICE]
    assert await run_benchmark(*args, resume=True) == 1
    assert await judge_benchmark(tmp_path, snapshot, config, resume=True) == 1
    for path in tmp_path.glob("*.json"):
        content = path.read_text(encoding="utf-8")
        for value in ("private-test-value", "target-v1", "sim.invalid", "judge-v1"):
            assert value not in content
    monkeypatch.setenv("KEY", "rotated")
    monkeypatch.setenv("SIM_URL", "https://sim.invalid/v1/")
    assert await run_benchmark(*args, resume=True) == 0
    monkeypatch.setenv("JUDGE", "judge-v2")
    with pytest.raises(ValueError, match="judge configuration changed"):
        await judge_benchmark(tmp_path, snapshot, config, resume=True)
    for name, value in [("TARGET", "target-v2"), ("SIM_URL", "https://new.invalid")]:
        with monkeypatch.context() as env:
            env.setenv(name, value)
            with pytest.raises(ValueError, match="changed"):
                await run_benchmark(*args, resume=True)
    assert calls == ["target-v1", "judge-v1"]


async def test_incremental_writes_invalidate_reports(tmp_path: Path, snapshot: RunSnapshot) -> None:
    reports = [tmp_path / name for name in ("report.md", "report.html")]
    args = snapshot, tmp_path, [TrackType.TRACK1]
    await run_benchmark(*args, [PersonaType.NOVICE], resume=True)
    await judge_benchmark(tmp_path, snapshot, snapshot.models, resume=True)
    for path in reports:
        path.touch()
    assert await run_benchmark(*args, [PersonaType.NOVICE], resume=True) == 0
    assert await judge_benchmark(tmp_path, snapshot, snapshot.models, resume=True) == 0
    assert all(path.exists() for path in reports)
    await run_benchmark(*args, [PersonaType.ADVANCED], resume=True)
    assert not any(path.exists() for path in reports)
    for path in reports:
        path.touch()
    await judge_benchmark(tmp_path, snapshot, snapshot.models, resume=True)
    assert not any(path.exists() for path in reports)


async def test_resume_rejects_incompatible_saved_spoiler_rules(
    tmp_path: Path, snapshot: RunSnapshot
) -> None:
    await run_benchmark(snapshot, tmp_path, [TrackType.TRACK1], [PersonaType.NOVICE], resume=True)
    await judge_benchmark(tmp_path, snapshot, snapshot.models, resume=True)
    path = tmp_path / "judged.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    row = json.loads(lines[0])
    row["spoiler_check"]["matched_rules"].append("turn 1: obsolete")
    lines[0] = json.dumps(row)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(ValueError, match="spoiler rules changed"):
        await judge_benchmark(tmp_path, snapshot, snapshot.models, resume=True)
    assert path.read_bytes() == before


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
