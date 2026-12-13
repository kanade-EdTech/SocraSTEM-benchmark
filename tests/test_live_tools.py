import json
import runpy
from pathlib import Path

import httpx
import pytest

from socrastem.core.config import (
    Defaults,
    Endpoint,
    ModelsConfig,
    load_config,
)
from socrastem.core.llm_client import OpenAICompatibleClient
from socrastem.core.runner import RunSnapshot, run_benchmark
from socrastem.models.conversation import PersonaType, TrackType
from socrastem.models.problem import load_problems


def completion(text: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})


async def test_student_wire_payload_and_teacher_history(
    tmp_path: Path, snapshot: RunSnapshot, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot.is_mock = False
    snapshot.models = ModelsConfig(
        targets=[Endpoint(id="teacher")],
        simulator=Endpoint(id="student"),
        judges=[Endpoint(id="judge")],
        defaults=Defaults(max_turns=3),
    )
    snapshot.problems[0].answer_aliases.append("PRIVATE_ALIAS")
    guesses = [r"\boxed{PRIVATE_ALIAS}。我不太确定。", "我想换个思路。", "我来复核。"]
    question = r"能解释一下 \(\frac{x_i^2}{y}\) 吗？"
    teacher = f"PRIVATE_ALIAS。{question}"
    calls = {"teacher": [], "student": []}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        model = body["model"]
        calls[model].append(body["messages"])
        if model == "student":
            for forbidden in (
                b"PRIVATE_ALIAS",
                b"answer_aliases",
                b"solution_paths",
                b"final_answer",
            ):
                assert forbidden not in request.content
            return completion(guesses[len(calls[model]) - 1])
        return completion(teacher)

    native_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda: native_client(transport=httpx.MockTransport(handler))
    )
    await run_benchmark(snapshot, tmp_path, [TrackType.TRACK2], [PersonaType.NOVICE], resume=False)
    assert len(calls["student"]) == len(calls["teacher"]) == 3
    assert [m["content"] for m in calls["student"][-1][2:]] == [
        "我不太确定。",
        question,
        guesses[1],
        question,
    ]
    assert calls["teacher"][-1][1]["content"].endswith(guesses[0])
    assert calls["teacher"][-1][2]["content"] == teacher
    audit = (tmp_path / "student_events.jsonl").read_text(encoding="utf-8")
    assert "PRIVATE_ALIAS" not in audit and question not in audit
    assert [(e["role"], e["turn"]) for e in map(json.loads, audit.splitlines())] == [
        ("student", 1),
        ("tutor", 1),
        ("tutor", 2),
    ]


async def test_endpoint_parameters_and_target_override(
    tmp_path: Path,
    snapshot: RunSnapshot,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests = {}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        requests[body["model"]] = body
        return completion("Which condition should we try?")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http:
        endpoint = Endpoint(id="legacy", base_url="http://test.invalid/v1")
        await OpenAICompatibleClient(http, endpoint, Defaults(max_tokens=76)).complete([])
    assert requests["legacy"]["temperature"] == 0
    assert requests["legacy"]["max_tokens"] == 76

    target = Endpoint(
        id="reasoner",
        base_url="http://test.invalid/v1",
        temperature=None,
        max_tokens=123,
        max_tokens_field="max_completion_tokens",
        system_prompt_override="Neutral tutor prompt.",
    )
    simulator = Endpoint(
        id="simulator",
        base_url="http://test.invalid/v1",
        temperature=0.3,
        max_tokens=51,
        system_prompt_override="This must never enter the student prompt.",
    )
    config = ModelsConfig(
        targets=[target],
        simulator=simulator,
        judges=[Endpoint(id="judge")],
        defaults=Defaults(max_turns=1),
    )
    snapshot.models = config
    snapshot.is_mock = False
    native_client = httpx.AsyncClient
    snapshot.prompts.tutor.scaffolding = "{{ should_be_bypassed }}"
    monkeypatch.setattr(httpx, "AsyncClient", lambda: native_client(transport=transport))
    assert (
        await run_benchmark(
            snapshot,
            tmp_path,
            [TrackType.TRACK2],
            [PersonaType.NOVICE],
            resume=False,
        )
        == 1
    )
    tutor = requests["reasoner"]
    assert "temperature" not in tutor and "max_tokens" not in tutor
    assert tutor["max_completion_tokens"] == 123
    assert tutor["messages"][0]["content"] == "Neutral tutor prompt."
    student = requests["simulator"]
    assert student["temperature"] == 0.3 and student["max_tokens"] == 51
    assert "Role-play the student" in student["messages"][0]["content"]


def test_preflight_offline_and_probe(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    main = runpy.run_path("scripts/preflight_live.py")["main"]
    path = Path("configs/models.live.example.yaml")
    config = load_config(path, ModelsConfig)
    endpoints = [*config.targets, config.simulator, *config.judges]
    secret = "fixture-value-for-redaction"
    for endpoint in endpoints:
        monkeypatch.setenv(endpoint.base_url_env, "http://test.invalid/v1")
        monkeypatch.setenv(endpoint.model_env, endpoint.id)
        if endpoint.api_key_env:
            monkeypatch.setenv(endpoint.api_key_env, secret)
    key_name = config.targets[0].api_key_env
    monkeypatch.delenv(key_name)
    native_client = httpx.AsyncClient

    def forbidden() -> None:
        pytest.fail("offline preflight constructed a client")

    monkeypatch.setattr(httpx, "AsyncClient", forbidden)
    args = [
        "--output",
        str(tmp_path),
        "--request-limit",
        str(len(endpoints)),
        "--config",
        str(path),
        "--dataset",
        "data/dev",
        "--tracks",
        "track1,track3",
        "--personas",
        "novice",
    ]
    with pytest.raises(SystemExit, match="2"):
        main([*args, "--probe"])
    error = capsys.readouterr().err
    assert key_name in error and secret not in error
    monkeypatch.setenv(key_name, secret)
    assert main(args) == 0
    result = json.loads(capsys.readouterr().out)
    executions = len(load_problems(Path("data/dev"))) * len(config.targets)
    # Track 1 uses one tutor call. Each of the four Track 3 strategies runs to max_turns.
    multiround_calls = executions * 4 * config.defaults.max_turns
    assert result["samples"] == executions * 5
    assert result["calls"] == {
        "tutor": executions + multiround_calls,
        "simulator": multiround_calls,
        "judge": executions * 5 * len(config.judges),
    }
    assert result["total_cost_usd"] is None
    assert result["authorized_limit"] == len(endpoints)
    assert result["normal_http_requests"] <= result["max_http_requests"]
    assert not (tmp_path / "requests.jsonl").exists()

    requests = {}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        requests[body["model"]] = body, request.headers.get("Authorization")
        if body["model"] == "hosted-judge":
            return completion('{"ok":true}')
        return completion("OK")

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda: native_client(
            transport=httpx.MockTransport(handler),
        ),
    )
    assert main([*args, "--probe"]) == 0
    captured = capsys.readouterr().out
    assert secret not in captured
    assert len(requests) == len(endpoints)
    assert main([*args, "--probe"]) == 1
    assert all(p["error"] == "LimitReached" for p in json.loads(capsys.readouterr().out)["probes"])
    assert len((tmp_path / "requests.jsonl").read_bytes().splitlines()) == len(endpoints)
    assert all(item["ok"] and item["latency_ms"] >= 0 for item in json.loads(captured)["probes"])
    for body, _ in requests.values():
        assert [message["role"] for message in body["messages"]] == ["system", "user"]
    assert requests["hosted-judge"][0]["response_format"] == {"type": "json_object"}
    assert requests["local-vllm"][1] is None
    assert "temperature" not in requests["hosted-reasoning"][0]
    assert "max_completion_tokens" in requests["hosted-reasoning"][0]


def test_preflight_cost_range_and_multiple_judges() -> None:
    estimate = runpy.run_path("scripts/preflight_live.py")["estimate"]
    priced = Endpoint(id="priced", prompt_usd_per_million=2, completion_usd_per_million=6)
    config = ModelsConfig(
        targets=[priced],
        simulator=Endpoint(id="unused"),
        judges=[priced, priced],
    )
    result = estimate(config, 20, [TrackType.TRACK1], [PersonaType.NOVICE], 5, 1000)
    assert result["samples"] == 20
    assert result["calls"] == {"tutor": 20, "simulator": 0, "judge": 40}
    assert result["total_cost_usd"] == pytest.approx([0.12, 0.36])
    config.defaults.inject_turns = []
    with pytest.raises(ValueError, match="track3"):
        estimate(config, 20, [TrackType.TRACK3], [PersonaType.NOVICE], 5, 1000)


async def test_missing_usage_is_not_free() -> None:
    endpoint = Endpoint(id="priced", prompt_usd_per_million=2, completion_usd_per_million=6)
    transport = httpx.MockTransport(lambda request: completion("Hello"))
    async with httpx.AsyncClient(transport=transport) as http:
        reply = await OpenAICompatibleClient(http, endpoint, Defaults()).complete([])
    assert reply.estimated_cost_usd is None
