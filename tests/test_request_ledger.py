import json
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from socrastem.cli import app
from socrastem.core.config import Defaults, Endpoint
from socrastem.core.runner import run_benchmark
from socrastem.core.snapshot import RunSnapshot
from socrastem.judge.rubric_judge import judge_benchmark
from socrastem.llm import ledger
from socrastem.llm.openai_compatible import OpenAICompatibleClient
from socrastem.llm.reconcile import reconcile
from socrastem.models.conversation import PersonaType, TrackType
from socrastem.models.evaluation import EvalResult

KEY = ("fixture", TrackType.TRACK2, PersonaType.NOVICE, None, "target")


def test_request_schemas() -> None:
    for name, model in [
        ("request", ledger.Reservation),
        ("request_event", ledger.RequestUpdate),
        ("request_state", ledger.Watermark),
    ]:
        schema = Path("data/schemas", name + ".schema.json")
        assert json.loads(schema.read_bytes()) == {
            **model.model_json_schema(),
            "$schema": "https://json-schema.org/draft/2020-12/schema",
        }


def test_two_processes_last_slot_and_interruption(tmp_path: Path) -> None:
    code = """
import sys
from pathlib import Path
from socrastem.llm import ledger
try:
    with ledger.accounting(Path(sys.argv[1]),'r',1), ledger.sample(None,'probe'):
        ledger.reserve('probe','endpoint','default',0)
        import os
        os._exit(0)
except ValueError:
    sys.exit(3)
"""
    procs = [subprocess.Popen([sys.executable, "-c", code, str(tmp_path)]) for _ in range(2)]
    assert sorted(p.wait(timeout=25) for p in procs) == [0, 3]
    assert reconcile(tmp_path)["roles"]["probe"]["unknown_status"] == 1
    with (
        ledger.accounting(tmp_path, "r"),
        ledger.sample(None, "probe"),
        pytest.raises(ledger.LimitReached),
    ):
        ledger.reserve("probe", "endpoint", "default", 0)
    path = tmp_path / "requests.jsonl"
    path.write_bytes(b"")
    with pytest.raises(ValueError, match="rolled back"), ledger.accounting(tmp_path, "r"):
        pytest.fail("ledger was reset")


async def test_retry_timeout_auth_and_zero_usage(tmp_path: Path) -> None:
    calls = []

    def send(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            raise httpx.ReadTimeout("sensitive-timeout")
        if len(calls) == 2:
            return httpx.Response(401, text="sensitive-response")
        if len(calls) == 3:
            return httpx.Response(429)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "sensitive-answer"}}],
                "usage": {"prompt_tokens": 0, "completion_tokens": 3},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as http:
        client = OpenAICompatibleClient(http, Endpoint(id="e"), Defaults(retry_attempts=2), "judge")
        messages = [{"role": "user", "content": "sensitive-question"}]
        with (
            pytest.raises(ledger.LimitReached),
            ledger.accounting(tmp_path, "run", 1),
            ledger.sample(KEY, "initial"),
        ):
            await client.complete(messages)
        with (
            pytest.raises(httpx.HTTPStatusError),
            ledger.accounting(tmp_path, "run", 4),
            ledger.sample(KEY, "initial"),
        ):
            await client.complete(messages)
        assert len(calls) == 2
        events = tmp_path / "request_events.jsonl"
        with events.open("ab") as stream:
            stream.write(b'{"ids":')
        with ledger.accounting(tmp_path, "run"), ledger.sample(KEY, "correction"):
            await client.complete(messages)
            ledger.update(validation="citation")
        with events.open("ab") as stream:
            stream.write(events.read_bytes())
        totals = reconcile(tmp_path)
        assert reconcile(tmp_path) == totals
        assert totals["requests"] == len(calls) == 4
        role = totals["roles"]["judge"]
        assert role["unknown_status"] == 1 and role["failed"] == 3
        assert role["missing_prompt"] == 3 and role["prompt_tokens"] == 0
        assert role["invalid_completion_tokens"] == 3 and role["invalid"] == 1
        assert "sensitive" not in events.read_text(encoding="utf-8")
        rows = ledger.reservations(tmp_path / "requests.jsonl")
        assert [r.attempt for r in rows] == [1, 2, 3, 4]
        assert [r.retry for r in rows] == [0, 0, 0, 1]
        assert len({r.request_id for r in rows}) == 4


def test_legacy_serial_replay_is_read_only(tmp_path: Path) -> None:
    events = []
    for i in range(1, 46):
        if i > 28:
            events.append({"event": "judge_attempt"})
        events.extend(
            [
                {"event": "reserved", "request": i},
                {"event": "http_response", "status": 200},
                {"event": "completion", "completion_tokens": 1},
            ]
        )
        if i > 28:
            events.append({"event": "validated" if i > 39 else "invalid_assessment"})
    (tmp_path / "events.jsonl").write_text(
        "".join(json.dumps(e) + "\n" for e in events), encoding="utf-8"
    )
    (tmp_path / "requests.jsonl").write_text(
        "".join(json.dumps({"request": i}) + "\\n" for i in range(1, 46)), encoding="utf-8"
    )
    before = {p: p.read_bytes() for p in tmp_path.iterdir()}
    args = ["audit", "--input", str(tmp_path)]
    results = [json.loads(CliRunner().invoke(app, args).output) for _ in range(2)]
    assert results[0] == results[1]
    assert results[0]["requests"] == 45
    stats = results[0]["roles"]["judge"]
    assert (stats["requests"], stats["invalid"], stats["valid"], stats["missing_prompt"]) == (
        17,
        11,
        6,
        17,
    )
    assert before == {p: p.read_bytes() for p in tmp_path.iterdir()}


async def test_snapshot_votes_and_drift(tmp_path: Path, snapshot: RunSnapshot) -> None:
    models = snapshot.models
    models.judges = [Endpoint(id="a"), Endpoint(id="b")]
    await run_benchmark(snapshot, tmp_path, [TrackType.TRACK3], [PersonaType.NOVICE], resume=True)
    await judge_benchmark(tmp_path, snapshot, models, resume=True)
    path = tmp_path / "judged.jsonl"
    before = path.read_bytes()
    for line in before.splitlines():
        row = EvalResult.model_validate_json(line)
        assert [v.judge_id for v in row.votes] == ["a", "b"]
        assert row.severity_sources
    with pytest.raises(ValueError, match="configuration changed"):
        await judge_benchmark(tmp_path, snapshot, models, resume=True, indexed_evidence=True)
    assert before == path.read_bytes()
    assert not (tmp_path / "requests.jsonl").exists()
