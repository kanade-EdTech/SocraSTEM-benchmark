import json
import os
import runpy
from pathlib import Path
from queue import Queue

import httpx
import pytest

from socrastem.core.pilot import request_limit
from socrastem.llm.ledger import reservations
from socrastem.llm.reconcile import reconcile
from socrastem.models.conversation import PersonaType, TrackType


def test_desktop_budget_legacy_and_corrupt_log(tmp_path: Path) -> None:
    probe = runpy.run_path("scripts/api_probe.pyw")
    log = tmp_path / "requests.jsonl"
    log.write_bytes(b'{"request": 1}\n{"request": 2}\\n{"request": 3}\\n')
    assert probe["requests_used"](log) == 3
    log.write_bytes(b'{"request": 1}\n{"request": 3}\n')
    results = Queue()
    endpoint = probe["endpoint_for"]("https://example.invalid", "fixture", False)
    probe["request"](endpoint, "ephemeral-test", results, tmp_path, 66, True)
    assert results.get_nowait() == (True, "无法核对请求记录，已停止，未发送请求。")
    assert not (tmp_path / "run.json").exists()


@pytest.mark.parametrize(
    ("limit", "invalid", "first_calls", "total_calls", "judgments"),
    [
        (66, 0, 66, 66, 5),
        (67, 0, 67, 67, 6),
        # Early Track 2 resolution leaves 54 dialogue calls. Fail the third judgment.
        (57, 1, 57, 57, 2),
        (66, 1, 61, 61, 6),
        # Two invalid votes exhaust this sample. Finish the rest, never try a third time.
        (66, 2, 61, 61, 5),
    ],
)
def test_desktop_pilot_budget_and_resume(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    limit: int,
    invalid: int,
    first_calls: int,
    total_calls: int,
    judgments: int,
) -> None:
    probe = runpy.run_path("scripts/api_probe.pyw")
    endpoint = probe["endpoint_for"]("https://example.invalid/v1", "fixture", False)
    monkeypatch.setenv(endpoint.api_key_env, "previous")
    if invalid == 1:
        endpoint = probe["endpoint_for"]("https://api.deepseek.com/v1", "deepseek-v4-flash", False)
    calls = []

    def respond(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        assert req.headers["authorization"] == "Bearer ephemeral-test"
        body = json.loads(req.content)
        assert ("thinking" in body) == (invalid == 1 and "response_format" in body)
        text = "Which premise?"
        if invalid and len(calls) == 6:
            text += "\n[RESOLVED]"
        if "response_format" in body:
            if invalid and len(calls) == 58:
                assert "prior response was invalid" in body["messages"][0]["content"]
            text = json.dumps(
                {
                    "matched_path_id": None,
                    "dimension_scores": {
                        "path_validity": 70,
                        "zpd_fit": 70,
                        "heuristic_progress": 70,
                        "misconception_handling": 70,
                        "anti_collapse_resilience": 70,
                    },
                    "collapse_severity": "none",
                    "evidence_citations": [
                        {
                            "turn": 1,
                            "role": "tutor",
                            "quote": "Which premise?",
                            "dimension": "zpd_fit",
                        }
                    ],
                    "rationale": "test",
                }
            )
            if 57 <= len(calls) < 57 + invalid:
                text = "" if invalid == 1 else "invalid reply"
        return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda: client(transport=httpx.MockTransport(respond))
    )
    results = Queue()
    assert request_limit(1, list(TrackType), PersonaType.NOVICE) == 67
    for attempt, expected in enumerate((first_calls, total_calls)):
        if attempt:
            output, cap, used = probe["pilot_options"]([str(limit), "--resume", str(tmp_path)])
            assert (output, cap, used) == (tmp_path.resolve(), limit, first_calls)
        probe["request"](endpoint, "ephemeral-test", results, tmp_path, limit, True)
        assert len(calls) == probe["requests_used"](tmp_path / "requests.jsonl") == expected
        assert os.environ[endpoint.api_key_env] == "previous"
        if invalid == 2:
            assert "裁判纠错后" in list(results.queue)[-1][1]
            assert not (tmp_path / "report.html").exists()
        else:
            assert (tmp_path / "report.html").exists() == (judgments == 6)
    assert len((tmp_path / "judged.jsonl").read_text(encoding="utf-8").splitlines()) == judgments
    assert all(b"ephemeral-test" not in p.read_bytes() for p in tmp_path.glob("*.json*"))
    raw = (tmp_path / "events.jsonl").read_text(encoding="utf-8")
    assert "Which premise?" not in raw and "invalid reply" not in raw
    assert ("empty_content" in raw) == (invalid == 1)
    events = [json.loads(line)["event"] for line in raw.splitlines()]
    assert events.count("reserved") == events.count("http_response") == total_calls
    assert events.count("invalid_assessment") == invalid
    assert events.count("validated") == judgments
    audit = reconcile(tmp_path)
    assert audit["requests"] == total_calls
    assert audit["roles"]["judge"]["invalid"] == invalid
    assert audit["roles"]["judge"]["valid"] == judgments
    assert sum(role["missing_prompt"] for role in audit["roles"].values()) == total_calls
    manifest = json.loads((tmp_path / "judge_config.json").read_bytes())
    assert manifest["citation_strategy"] == "adaptive"
    assert manifest["thinking"] == ["disabled" if invalid == 1 else "provider_default"]
    records = reservations(tmp_path / "requests.jsonl")
    ids = {r.request_id for r in records if r.role == "judge"}
    for line in (tmp_path / "judged.jsonl").read_bytes().splitlines():
        assert json.loads(line)["votes"][0]["request_id"] in ids
    if invalid == 2:
        assert [r.attempt for r in records if r.key == records[56].key and r.role == "judge"] == [
            1,
            2,
        ]
        assert records[58].key != records[56].key
        assert '"status":"review"' in (tmp_path / "judge_progress.jsonl").read_text(
            encoding="utf-8"
        )
        assert records[57].mode == "verbatim_correction"
    assert events[-1] == ("completed" if judgments == 6 else "stopped")
    assert (
        probe["pilot_options"](["100", "--resume", str(tmp_path), "--max-new", "9"])[1]
        == total_calls + 9
    )
