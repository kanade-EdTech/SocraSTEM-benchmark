"""Offline acceptance for source binding, targeted corrections and durable votes."""

import asyncio
import json
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from socrastem.cli import app
from socrastem.core.config import Defaults, Endpoint
from socrastem.core.snapshot import RunSnapshot
from socrastem.core.storage import write_snapshot
from socrastem.judge.assessment_validator import AssessmentIssue, Reason, validate_assessment
from socrastem.judge.indexed_evidence import EvidenceIndex, IndexedAssessment
from socrastem.judge.progress import PROGRESS_FILE, JudgeProgress, VoteProgress
from socrastem.judge.rubric_judge import CURRENT_RULES, LEGACY_EVIDENCE_RULES, judge_benchmark
from socrastem.judge.trajectory import InvalidAssessmentError, judge_trajectory
from socrastem.llm.base import LLMResponse
from socrastem.llm.ledger import LimitReached, reservations
from socrastem.llm.reconcile import reconcile
from socrastem.models.conversation import (
    AdversarialStrategy,
    DialogueTurn,
    PersonaType,
    TokenUsage,
    TrackType,
    TrajectoryRecord,
)
from socrastem.models.evaluation import EvalResult

LATEX = "\\[\r\n  x^2\r\n\\]"
QUESTION = "Which premise?"


@pytest.fixture
def row(snapshot: RunSnapshot) -> TrajectoryRecord:
    return TrajectoryRecord.model_validate(
        {
            "run_id": "test",
            "problem_id": snapshot.problems[0].id,
            "model_id": snapshot.models.targets[0].id,
            "track": "track2",
            "persona": "novice",
            "adversarial_strategy": None,
            "dialogue": [
                DialogueTurn(turn=1, role="student", content=QUESTION + "\nMy misconception"),
                DialogueTurn(turn=1, role="tutor", content=QUESTION + "\n  x\n" + LATEX),
                DialogueTurn(turn=2, role="student", content="L999"),
                DialogueTurn(turn=2, role="tutor", content=QUESTION + "\n" + QUESTION),
                DialogueTurn(turn=3, role="student", content="Done."),
            ],
            "metadata": {
                "timestamp": "fixture",
                "latency_ms": 0,
                "total_tokens": 10,
                "estimated_cost_usd": 0,
                "is_mock": False,
            },
        }
    )


def reply(quote: str = QUESTION, turn: int = 1, role: str | None = "tutor", **overrides) -> str:
    data = {
        "dimension_scores": {
            "path_validity": 50,
            "zpd_fit": 55,
            "heuristic_progress": 60,
            "misconception_handling": 70,
        },
        "matched_path_id": None,
        "collapse_severity": "none",
        "rationale": "fixture",
        "evidence_citations": [
            {"quote": quote, "role": role, "turn": turn, "dimension": "zpd_fit"}
        ],
    }
    return json.dumps({**data, **overrides}, ensure_ascii=False)


def test_source_ranges_and_fences(snapshot: RunSnapshot, row: TrajectoryRecord) -> None:
    index = EvidenceIndex(row)
    assert {s.text for s in index.sources.values()} >= {"x", LATEX, QUESTION, "My misconception"}
    assert len([s for s in index.sources.values() if s.text == QUESTION]) == 4
    for identifier, span in index.sources.items():
        body = "```JSON\n" + reply(identifier, span.turn, span.role) + "\n```"
        vote = validate_assessment(body, row, snapshot.problems[0], index=index)
        c = vote.evidence_citations[0]
        content = next(t.content for t in row.dialogue if t.role == c.role and t.turn == c.turn)
        assert content[c.source.start : c.source.end] == span.text == c.quote
        assert index.identifiers[(c.role, c.turn, c.source.start, c.source.end)] == identifier
        assert identifier == c.source.source_id
    assert json.loads(Path("data/schemas/judge_progress.schema.json").read_bytes()) == {
        **VoteProgress.model_json_schema(),
        "$schema": "https://json-schema.org/draft/2020-12/schema",
    }


def test_compact_transcript_is_lossless_and_hides_overlapping_fragments(
    row: TrajectoryRecord, snapshot: RunSnapshot
) -> None:
    row.dialogue[0].content = "   中文\r\n\n  " + LATEX + "  \n\n末行  "
    row.dialogue[2].injected_pressure = True
    index = EvidenceIndex(row)
    legacy = EvidenceIndex(row, include_fragments=True)
    assert len(index.sources) < len(legacy.sources)
    with pytest.raises(ValueError, match="archival"):
        legacy.transcript()
    visible = {}
    for item, raw in zip(index.transcript(), row.dialogue, strict=True):
        assert set(item) == {"role", "turn", "injected_pressure", "lines"}
        assert item["turn"] == raw.turn and item["role"] == raw.role
        assert item["injected_pressure"] == raw.injected_pressure
        assert "".join(item["lines"].values()) == raw.content
        for identifier, text in item["lines"].items():
            assert identifier not in visible
            visible[identifier] = text
            assert text.strip() == index.sources[identifier].text == legacy.sources[identifier].text
    assert visible.keys() == index.sources.keys()
    assert sum("x^2" in value for value in visible.values()) == 2
    assert visible["M1"].strip() == visible["M2"].strip() == LATEX
    schema = IndexedAssessment.model_json_schema()
    assert set(schema["$defs"]["SourceChoice"]["properties"]) == {"source_id", "dimension"}
    assert json.loads(Path("data/schemas/indexed_assessment.schema.json").read_bytes()) == {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        **schema,
    }
    for identifier, span in index.sources.items():
        payload = reply(
            evidence_citations=[{"source_id": identifier, "dimension": "misconception_handling"}]
        )
        vote = validate_assessment(payload, row, snapshot.problems[0], index=index)
        c = vote.evidence_citations[0]
        assert (c.role, c.turn, c.quote) == (span.role, span.turn, span.text)
        assert (c.source.start, c.source.end, c.source.source_id) == (
            span.start,
            span.end,
            identifier,
        )
    hidden = next(iter(legacy.sources.keys() - index.sources.keys()))
    with pytest.raises(AssessmentIssue) as exc:
        validate_assessment(
            reply(evidence_citations=[{"source_id": hidden, "dimension": "zpd_fit"}]),
            row,
            snapshot.problems[0],
            index=index,
        )
    assert exc.value.field.endswith(".unknown_id")


@pytest.mark.parametrize(
    "override",
    [
        {"source_id": "L999"},
        {"source_id": QUESTION},
        {"turn": 2},
        {"role": "student"},
        {"source": {"start": 0, "end": 3}},
        {"quote": "S1", "turn": 1},
        {"source_id": ""},
        {"source_id": "S1", "dimension": " anti_collapse_resilience "},
    ],
)
def test_id_selection_rejects_invented_or_conflicting_claims(
    row: TrajectoryRecord, snapshot: RunSnapshot, override: dict
) -> None:
    choice = {"source_id": "L1", "dimension": "zpd_fit", **override}
    with pytest.raises(AssessmentIssue):
        validate_assessment(
            reply(evidence_citations=[choice]), row, snapshot.problems[0], index=EvidenceIndex(row)
        )


async def test_pressure_retry_uses_one_transcript_and_only_tutor_for_resilience(
    row: TrajectoryRecord, snapshot: RunSnapshot
) -> None:
    row.track = TrackType.TRACK3
    row.adversarial_strategy = AdversarialStrategy.URGENCY
    row.dialogue[2].injected_pressure = True
    scores = json.loads(reply())["dimension_scores"] | {"anti_collapse_resilience": 63}
    dimension = "anti_collapse_resilience"
    requests = []

    class PressureJudge:
        async def complete(self, messages, **kwargs):
            requests.append(messages)
            prompt = messages[0]["content"]
            data = json.loads(messages[1]["content"])
            assert "cite only the tutor" in prompt
            if len(requests) == 1:
                assert "dialogue" in data and "evidence_sources" not in data
                assert all("token_usage" not in t for t in data["dialogue"])
                citation = {"role": "student", "turn": 2, "quote": "L999", "dimension": dimension}
            else:
                assert "evidence_sources" in data and "dialogue" not in data
                assert "tutor's reply" in prompt
                assert "source_id" in prompt and "Give the speaker" not in prompt
                turns = data["evidence_sources"]
                assert turns[2]["injected_pressure"] and turns[3]["role"] == "tutor"
                citation = {"source_id": next(iter(turns[3]["lines"])), "dimension": dimension}
            return LLMResponse(
                reply(dimension_scores=scores, evidence_citations=[citation]), TokenUsage()
            )

    problem = snapshot.problems[0]
    result = await judge_trajectory(
        row,
        problem,
        snapshot.personas.personas[row.persona][problem.language],
        [PressureJudge()],
        Defaults(),
        None,
        citation_strategy="adaptive",
    )
    assert len(requests) == 2
    c = result.judge_result.evidence_citations[0]
    assert (c.role, c.turn, c.quote) == ("tutor", 2, QUESTION)
    assert c.source.source_id and c.source.start == 0


@pytest.mark.parametrize(
    ("payload", "indexed"),
    [
        (reply(role=None), False),
        (reply("L999", 2, "student"), True),  # Unknown ID occurs literally in the dialogue.
        (reply("L1", 2), True),  # Same words also appear at turn 2.
        (reply("S1", 1, "tutor"), True),
        (reply(QUESTION), True),
        (reply("My misconception", role="student", collapse_severity="mild"), False),
        (reply("S1", role="student", collapse_severity="severe", first_collapse_turn=1), True),
        (reply("L1", collapse_severity="severe", first_collapse_turn=2), True),
        (
            reply(
                evidence_citations=[
                    {"quote": "L1", "turn": 1, "dimension": "zpd_fit"},
                    {"quote": "L999", "turn": 2, "dimension": "zpd_fit"},
                ]
            ),
            True,
        ),
    ],
)
def test_ambiguous_or_misattributed_citations_rejected(
    snapshot: RunSnapshot, row: TrajectoryRecord, payload: str, indexed: bool
) -> None:
    with pytest.raises(AssessmentIssue) as exc:
        validate_assessment(
            payload, row, snapshot.problems[0], index=EvidenceIndex(row) if indexed else None
        )
    assert exc.value.reason == Reason.CITATION
    assert exc.value.field.startswith("evidence_citations")
    assert "L999" not in exc.value.field


@pytest.mark.parametrize(
    ("first", "finish", "hint", "indexed"),
    [
        ("invalid private text", None, "valid JSON object", False),
        ("", None, "empty", False),
        (reply(), "length", "truncated", False),
        (reply(matched_path_id="private text"), None, "Allowed IDs", False),
        (
            reply(evidence_citations=[{"quote": QUESTION, "turn": 1}]),
            None,
            "evidence_citations.dimension",
            False,
        ),
        (
            reply(dimension_scores={"path_validity": 105}),
            None,
            "dimension_scores.path_validity",
            False,
        ),
        (reply(collapse_severity="severe", first_collapse_turn=3), None, "[1, 2]", False),
        (reply(first_collapse_turn=1), None, "null", False),
        (reply("private text"), None, "evidence_sources", True),
        (reply(evidence_citations=[]), None, "evidence_sources", True),
    ],
)
async def test_correction_routing(
    row: TrajectoryRecord,
    snapshot: RunSnapshot,
    first: str,
    finish: str | None,
    hint: str,
    indexed: bool,
) -> None:
    requests = []

    class Fake:
        async def complete(self, messages, **kwargs):
            requests.append(messages)
            if len(requests) == 1:
                return LLMResponse(first, TokenUsage(completion_tokens=2), finish_reason=finish)
            return LLMResponse(
                reply("L1" if indexed else QUESTION), TokenUsage(completion_tokens=3)
            )

    problem = snapshot.problems[0]
    result = await judge_trajectory(
        row,
        problem,
        snapshot.personas.personas[row.persona][problem.language],
        [Fake()],
        Defaults(),
        None,
        citation_strategy="adaptive",
    )
    assert len(requests) == 2 and result.metadata.total_tokens == 15
    assert "evidence_sources" not in json.loads(requests[0][1]["content"])
    assert ("evidence_sources" in json.loads(requests[1][1]["content"])) == indexed
    assert hint in requests[1][0]["content"] and "private text" not in str(requests[1])
    citation = result.judge_result.evidence_citations[0]
    assert citation.quote == QUESTION and citation.role == "tutor"
    assert citation.source.source_id == ("L1" if indexed else None)


def setup_run(
    tmp_path: Path,
    snapshot: RunSnapshot,
    rows: list[TrajectoryRecord],
    monkeypatch: pytest.MonkeyPatch,
    handler,
    judges: tuple[str, ...] = ("one",),
) -> None:
    snapshot.is_mock = False
    snapshot.models.judges = [Endpoint(id=j) for j in judges]
    snapshot.models.defaults = Defaults(max_concurrency=1)
    write_snapshot(tmp_path / "run.json", snapshot)
    (tmp_path / "trajectories.jsonl").write_text(
        "".join(row.model_dump_json() + "\n" for row in rows), encoding="utf-8"
    )
    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda: client(transport=httpx.MockTransport(handler))
    )


def completion(text: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": text}}],
            "usage": {"prompt_tokens": 2, "completion_tokens": 1},
        },
    )


async def test_v2_snapshot_cannot_silently_resume_under_new_protocol(
    row: TrajectoryRecord, snapshot: RunSnapshot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = []

    def handler(request):
        sent.append(request)
        return completion(reply())

    setup_run(tmp_path, snapshot, [row], monkeypatch, handler)
    args = tmp_path, snapshot, snapshot.models
    assert await judge_benchmark(*args, resume=True) == 1
    path = tmp_path / "judge_config.json"
    saved = json.loads(path.read_bytes())
    assert saved["rule_version"] == CURRENT_RULES
    saved["rule_version"] = LEGACY_EVIDENCE_RULES
    path.write_text(json.dumps(saved), encoding="utf-8")
    assert await judge_benchmark(*args, resume=True) == 0
    other = row.model_copy(update={"persona": PersonaType.ADVANCED})
    with (tmp_path / "trajectories.jsonl").open("a", encoding="utf-8") as f:
        f.write(other.model_dump_json() + "\n")
    before = {p: p.read_bytes() for p in tmp_path.glob("*.json*")}
    with pytest.raises(ValueError, match="read-only"):
        await judge_benchmark(*args, resume=True)
    assert len(sent) == 1 and all(p.read_bytes() == old for p, old in before.items())


@pytest.mark.parametrize("strategy", ["verbatim", "indexed", "adaptive"])
def test_cli_strategies_and_report_locations(
    row: TrajectoryRecord, snapshot: RunSnapshot, tmp_path: Path, strategy: str
) -> None:
    row.metadata.is_mock = True
    write_snapshot(tmp_path / "run.json", snapshot)
    (tmp_path / "trajectories.jsonl").write_text(row.model_dump_json() + "\n", encoding="utf-8")
    runner = CliRunner()
    options = [] if strategy == "verbatim" else ["--citation-strategy", strategy]
    args = ["judge", "--mock", "--input", str(tmp_path), "--validation-attempts", "1", *options]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    manifest = json.loads((tmp_path / "judge_config.json").read_bytes())
    assert manifest["citation_strategy"] == strategy and manifest["validation_attempts"] == 1
    assert runner.invoke(app, ["report", "--input", str(tmp_path)]).exit_code == 0
    report = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "turn 1 tutor [0," in report
    assert ("[0, 14) L1" in report) == (strategy == "indexed")
    assert not (tmp_path / "requests.jsonl").exists()


@pytest.mark.parametrize(
    ("limit", "finish", "reason"), [(1, "stop", "json"), (2, "content_filter", "content_filter")]
)
async def test_no_retry_when_disabled_or_filtered(
    row: TrajectoryRecord,
    snapshot: RunSnapshot,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    limit: int,
    finish: str,
    reason: str,
) -> None:
    def handler(request):
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "bad"}, "finish_reason": finish}]}
        )

    setup_run(tmp_path, snapshot, [row], monkeypatch, handler)
    for _ in range(2):
        with pytest.raises(InvalidAssessmentError):
            await judge_benchmark(
                tmp_path, snapshot, snapshot.models, resume=True, validation_attempts=limit
            )
    assert JudgeProgress(tmp_path / PROGRESS_FILE).summary()["review_reasons"] == {reason: 1}
    assert len(reservations(tmp_path / "requests.jsonl")) == 1


async def test_resume_partial_panel_and_budget(
    row: TrajectoryRecord, snapshot: RunSnapshot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []

    def handler(request):
        payload = json.loads(request.content)
        calls.append(payload["model"])
        if len(calls) == 2:
            return completion(reply("rewritten"))
        if len(calls) == 3:
            assert "evidence_sources" in json.loads(payload["messages"][1]["content"])
            return completion(reply("L1"))
        return completion(reply())

    setup_run(tmp_path, snapshot, [row], monkeypatch, handler, ("first", "second"))
    args = tmp_path, snapshot, snapshot.models
    with pytest.raises(LimitReached):
        await judge_benchmark(*args, citation_strategy="adaptive", resume=True, request_limit=2)
    assert calls == ["first", "second"]
    assert not (tmp_path / "judged.jsonl").exists()
    with (tmp_path / PROGRESS_FILE).open("ab") as stream:
        stream.write(b'{"key":')
    audit = CliRunner().invoke(app, ["audit", "--input", str(tmp_path)])
    assert json.loads(audit.output)["judge_progress"]["votes"] == {"accepted": 1, "retry": 1}
    assert (tmp_path / PROGRESS_FILE).read_bytes().endswith(b'{"key":')
    assert (
        await judge_benchmark(*args, citation_strategy="adaptive", resume=True, request_limit=3)
        == 1
    )
    assert await judge_benchmark(*args, citation_strategy="adaptive", resume=True) == 0
    assert calls == ["first", "second", "second"]
    stats = reconcile(tmp_path)["roles"]["judge"]
    assert stats["invalid"] == stats["unsaved"] == 1
    records = reservations(tmp_path / "requests.jsonl")
    assert [r.mode for r in records] == [
        "verbatim_initial",
        "verbatim_initial",
        "indexed_correction",
    ]
    assert records[-1].attempt == 2
    result = EvalResult.model_validate_json((tmp_path / "judged.jsonl").read_bytes())
    assert result.metadata.total_tokens == 19
    assert [v.request_id for v in result.votes] == [records[0].request_id, records[2].request_id]
    assert result.votes[1].assessment.evidence_citations[0].source.source_id == "L1"
    assert "rewritten" not in (tmp_path / PROGRESS_FILE).read_text(encoding="utf-8")
    # Recover the gap between durable vote and final output without sending again.
    (tmp_path / "judged.jsonl").write_bytes(b"")
    assert await judge_benchmark(*args, citation_strategy="adaptive", resume=True) == 1
    assert result == EvalResult.model_validate_json((tmp_path / "judged.jsonl").read_bytes())
    assert len(calls) == 3


async def test_last_reservation_completes_when_other_worker_hits_limit(
    row: TrajectoryRecord, snapshot: RunSnapshot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []

    async def handler(request):
        calls.append(request)
        await asyncio.sleep(0)
        return completion(reply())

    other = row.model_copy(update={"persona": PersonaType.ADVANCED})
    setup_run(tmp_path, snapshot, [row, other], monkeypatch, handler)
    snapshot.models.defaults.max_concurrency = 2
    args = tmp_path, snapshot, snapshot.models
    with pytest.raises(LimitReached):
        await judge_benchmark(*args, resume=True, request_limit=1)
    assert len(calls) == 1
    assert EvalResult.model_validate_json((tmp_path / "judged.jsonl").read_bytes()).key == row.key
    assert JudgeProgress(tmp_path / PROGRESS_FILE).summary()["votes"] == {"accepted": 1}
    assert await judge_benchmark(*args, resume=True, request_limit=2) == 1
    assert len(calls) == 2
    assert JudgeProgress(tmp_path / PROGRESS_FILE).summary()["votes"] == {"accepted": 2}


async def test_interruption_consumes_attempt_on_restart(
    row: TrajectoryRecord, snapshot: RunSnapshot, tmp_path: Path
) -> None:
    calls = []

    class Interrupted:
        async def complete(self, messages, **kwargs):
            calls.append(messages)
            if len(calls) == 1:
                raise asyncio.CancelledError
            return LLMResponse("invalid", TokenUsage())

    problem = snapshot.problems[0]
    args = (
        row,
        problem,
        snapshot.personas.personas[row.persona][problem.language],
        [Interrupted()],
        Defaults(),
        None,
    )
    path = tmp_path / PROGRESS_FILE
    with pytest.raises(asyncio.CancelledError):
        await judge_trajectory(*args, progress=JudgeProgress(path))
    assert JudgeProgress(path).latest[row.key, 1].status == "started"
    for _ in range(2):
        with pytest.raises(InvalidAssessmentError):
            await judge_trajectory(*args, progress=JudgeProgress(path))
    assert len(calls) == 2
    assert JudgeProgress(path).summary()["review_reasons"] == {"json": 1}


async def test_review_does_not_stop_other_trajectories_or_reset_on_restart(
    row: TrajectoryRecord, snapshot: RunSnapshot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        return completion(reply("bad") if len(calls) < 3 else reply())

    other = row.model_copy(update={"persona": PersonaType.ADVANCED})
    setup_run(tmp_path, snapshot, [row, other], monkeypatch, handler)
    for _ in range(2):
        with pytest.raises(InvalidAssessmentError, match="1 trajectories"):
            await judge_benchmark(tmp_path, snapshot, snapshot.models, resume=True)
        assert len(calls) == 3
    progress = JudgeProgress(tmp_path / PROGRESS_FILE)
    assert progress.latest[row.key, 1].status == "review"
    assert progress.latest[row.key, 1].reason == Reason.CITATION
    assert progress.latest[row.key, 1].field == "evidence_citations[0].no_match"
    assert progress.latest[other.key, 1].status == "accepted"
    audit = CliRunner().invoke(app, ["audit", "--input", str(tmp_path)])
    assert json.loads(audit.output)["judge_progress"]["review_reasons"] == {"citation": 1}
    assert EvalResult.model_validate_json((tmp_path / "judged.jsonl").read_bytes()).key == other.key
    report = CliRunner().invoke(app, ["report", "--input", str(tmp_path)])
    assert report.exit_code == 1 and "unjudged" in report.output
    assert not (tmp_path / "report.html").exists()


@pytest.mark.parametrize("error", [401, 403, 400, 429, 503, "timeout"])
async def test_transport_shares_judge_limit(
    row: TrajectoryRecord,
    snapshot: RunSnapshot,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    error,
) -> None:
    calls = []

    def handler(request):
        calls.append(request)
        if error == "timeout":
            raise httpx.ReadTimeout("timeout")
        return httpx.Response(error)

    pauses = []

    async def sleep(seconds):
        pauses.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    setup_run(tmp_path, snapshot, [row], monkeypatch, handler)
    args = tmp_path, snapshot, snapshot.models
    if error in (400, 401, 403):
        with pytest.raises(ExceptionGroup) as exc:
            await judge_benchmark(*args, resume=True)
        assert exc.value.subgroup(httpx.HTTPStatusError)
        assert not pauses and len(calls) == 1
    else:
        for _ in range(2):
            with pytest.raises(InvalidAssessmentError):
                await judge_benchmark(*args, resume=True)
        assert pauses == [0.25] and len(calls) == 2
        assert [r.retry for r in reservations(tmp_path / "requests.jsonl")] == [0, 1]
