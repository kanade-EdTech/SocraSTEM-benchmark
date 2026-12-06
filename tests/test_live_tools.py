import json
import runpy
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
from socrastem.core.llm_client import OpenAICompatibleClient
from socrastem.core.runner import RunSnapshot, run_benchmark
from socrastem.models.conversation import PersonaType, TrackType
from socrastem.models.problem import load_problems


def completion(text: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})


async def test_endpoint_parameters_and_target_override(
    tmp_path: Path,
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
    snapshot = RunSnapshot(
        models=config,
        personas=load_config(Path("configs/personas.yaml"), PersonasConfig),
        scripts=load_config(Path("configs/adversarial_scripts.yaml"), ScriptsConfig),
        problems=load_problems(Path("data/dev"))[:1],
        is_mock=False,
    )
    native_client = httpx.AsyncClient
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
    assert result["samples"] == 300
    assert result["calls"] == {"tutor": 1500, "simulator": 1440, "judge": 300}
    assert result["total_cost_usd"] is None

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
