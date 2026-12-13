import asyncio
import json
import runpy
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from socrastem.cli import app
from socrastem.core.config import Defaults, Endpoint, ModelsConfig
from socrastem.core.runner import run_benchmark
from socrastem.core.snapshot import RunSnapshot
from socrastem.llm.retry import event_sink
from socrastem.models.conversation import PersonaType, TrackType, TrajectoryRecord
from socrastem.simulator.file_client import (
    FILE_STUDENT_URL,
    FileStudentClient,
    StudentReply,
    StudentRequest,
    submit_reply,
)

MESSAGES = [{"role": "user", "content": r"检查 \frac{1}{2} 和 x_1^2"}]
KEY = ("sample", TrackType.TRACK2, PersonaType.NOVICE, None, "teacher")


async def wait_for_requests(root: Path, count: int = 1) -> list[Path]:
    async with asyncio.timeout(3):
        while len(paths := list(root.glob("*/request.json"))) < count:
            await asyncio.sleep(0.01)
    return paths


def test_exchange_schemas() -> None:
    for name, model in (("student_request", StudentRequest), ("student_reply", StudentReply)):
        schema = Path(f"data/schemas/{name}.schema.json")
        assert json.loads(schema.read_bytes()) == {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            **model.model_json_schema(),
        }


async def test_only_published_response_is_consumed(tmp_path: Path) -> None:
    client = FileStudentClient.for_sample(tmp_path, KEY, 5)
    task = asyncio.create_task(client.complete(MESSAGES, metadata={"turn": 2}))
    (path,) = await wait_for_requests(tmp_path)
    request = StudentRequest.model_validate_json(path.read_bytes())
    assert request.turn == 2 and request.request_id == path.parent.name
    assert request.messages[0].content == MESSAGES[0]["content"]
    source = path.with_name("reply.txt")
    source.write_bytes(b"unfinished")
    path.with_name("response.tmp").write_bytes(b'{"text":')
    await asyncio.sleep(0.15)
    assert not task.done()
    formula = "试一下\r\n" + r"\frac{x_{i}^2}{y^3} \cdot \frac12 \\[2pt]" + "\r\n"
    source.write_bytes(formula.encode("utf-8-sig"))
    result = CliRunner().invoke(app, ["student-reply", str(path)])
    assert result.exit_code == 0, result.output
    response = await task
    assert response.text == formula
    assert source.read_bytes() == formula.encode("utf-8-sig")
    assert response.estimated_cost_usd is None


async def test_control_damage_preserves_source_and_logs_offsets(tmp_path: Path) -> None:
    events = []
    client = FileStudentClient.for_sample(tmp_path, KEY, 5)
    task = asyncio.create_task(client.complete(MESSAGES, metadata={"turn": 2}))
    (path,) = await wait_for_requests(tmp_path)
    source = path.with_name("reply.txt")
    raw = "中\x0crac12+秘密\x0crac12"
    source.write_bytes(raw.encode("utf-8"))
    token = event_sink.set(lambda name, fields: events.append((name, fields)))
    try:
        with pytest.raises(ValueError, match=r"U\+000C at offset 1"):
            submit_reply(path)
    finally:
        event_sink.reset(token)
    assert [f["offset"] for n, f in events if n == "invalid_student_text"] == [1, 10]
    assert "秘密" not in str(events)
    assert source.read_bytes().decode("utf-8") == raw
    assert not path.with_name("response.json").exists()
    # An external writer bypassing the submit helper is checked on receipt too.
    path.with_name("response.json").write_text(
        StudentReply(request_id=path.parent.name, turn=2, text=raw).model_dump_json(),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match=r"U\+000C"):
        await task


@pytest.mark.parametrize("defect", ["wrong_turn", "wrong_digest", "partial"])
async def test_invalid_response_fails_closed(tmp_path: Path, defect: str) -> None:
    client = FileStudentClient.for_sample(tmp_path, KEY, 5)
    task = asyncio.create_task(client.complete(MESSAGES, metadata={"turn": 1}))
    (path,) = await wait_for_requests(tmp_path)
    reply = StudentReply(
        request_id="a" * 64 if defect == "wrong_digest" else path.parent.name,
        turn=2 if defect == "wrong_turn" else 1,
        text="private text",
    )
    data = reply.model_dump_json()
    path.with_name("response.json").write_text(
        data[:-1] if defect == "partial" else data, encoding="utf-8"
    )
    with pytest.raises(ValueError, match="mismatch|Invalid student response") as error:
        await task
    assert "private text" not in str(error.value)


async def test_timeout_and_mutated_request(tmp_path: Path) -> None:
    client = FileStudentClient.for_sample(tmp_path, KEY, 0.02)
    with pytest.raises(TimeoutError, match="turn 1"):
        await client.complete(MESSAGES, metadata={"turn": 1})
    (path,) = await wait_for_requests(tmp_path)
    request = StudentRequest.model_validate_json(path.read_bytes())
    request.messages[0].content = "different question"
    path.write_text(request.model_dump_json(), encoding="utf-8")
    with pytest.raises(ValueError, match="digest mismatch"):
        submit_reply(path)


async def test_runner_binds_concurrent_samples_and_skips_student_http(
    tmp_path: Path, snapshot: RunSnapshot, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot.models = ModelsConfig(
        targets=[Endpoint(id="teacher-A"), Endpoint(id="teacher-B")],
        simulator=Endpoint(id="luna", base_url=FILE_STUDENT_URL),
        judges=[Endpoint(id="judge")],
        defaults=Defaults(max_turns=1, timeout_seconds=5),
    )
    args = (snapshot, tmp_path, [TrackType.TRACK2], [PersonaType.NOVICE])
    root = tmp_path / "student_exchange"
    assert await run_benchmark(*args, resume=False) == 2
    assert not root.exists()
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body["model"])
        text = '{"ok":true}' if body["model"] == "judge" else "What do you think?"
        return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})

    native_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda: native_client(transport=httpx.MockTransport(handler))
    )
    preflight = runpy.run_path("scripts/preflight_live.py")
    assert not preflight["check_environment"](snapshot.models)
    assert len(await preflight["live_probe"](snapshot.models)) == 3
    snapshot.is_mock = False
    task = asyncio.create_task(run_benchmark(*args, resume=False))
    paths = await wait_for_requests(root, 2)
    requests = [StudentRequest.model_validate_json(path.read_bytes()) for path in paths]
    assert requests[0].messages == requests[1].messages
    assert requests[0].sample_id != requests[1].sample_id
    for index, path in enumerate(reversed(paths)):
        assert "teacher-" not in path.read_text(encoding="utf-8")
        path.with_name("reply.txt").write_text(f"独立回答 {index}", encoding="utf-8")
        submit_reply(path)
    assert await task == 2
    assert await run_benchmark(*args, resume=True) == 0
    assert sorted(calls) == ["judge", "teacher-A", "teacher-A", "teacher-B", "teacher-B"]
    records = [
        TrajectoryRecord.model_validate_json(line)
        for line in (tmp_path / "trajectories.jsonl").read_bytes().splitlines()
    ]
    assert {r.dialogue[0].content for r in records} == {"独立回答 0", "独立回答 1"}
    audit = (tmp_path / "student_events.jsonl").read_text(encoding="utf-8")
    assert "独立回答" not in audit and "messages" not in audit
    events = [json.loads(line) for line in audit.splitlines()]
    for index, path in enumerate(reversed(paths)):
        matching = [e for e in events if e["request_id"] == path.parent.name]
        assert [e["event"] for e in matching] == ["student_waiting", "student_reply_received"]
        record = next(r for r in records if r.dialogue[0].content == f"独立回答 {index}")
        assert all(tuple(e["key"]) == record.key for e in matching)
