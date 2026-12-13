"""Synthetic cases only. No user credentials, saved conversations or live API."""

import json
import runpy
from collections import Counter
from pathlib import Path

import httpx
import pytest

from socrastem.calibration.paired import Plan, evaluate_pairs, freeze, schedule
from socrastem.calibration.paired_metrics import Trial, read_trial, verify_evidence
from socrastem.calibration.paired_report import analyze
from socrastem.calibration.paired_review import Form, Submission, compare_reviews, make_form
from socrastem.core.storage import write_snapshot
from socrastem.llm import ledger
from socrastem.llm.checkpoint import CheckpointClient, TurnCheckpoint
from socrastem.llm.openai_compatible import OpenAICompatibleClient
from socrastem.llm.reconcile import reconcile
from socrastem.models.conversation import PersonaType, TrackType

script = runpy.run_path("scripts/paired_trial.py")


@pytest.fixture
async def trial(tmp_path: Path) -> Trial:
    run = script["snapshot"](True)
    await script["generate"](tmp_path, run, 0)
    await evaluate_pairs(tmp_path, run, None, 0)
    return read_trial(tmp_path)


async def test_randomization_resume_and_frozen_arms(tmp_path: Path, trial: Trial) -> None:
    assert len(trial.rows) == 24
    assert len({p.subject for p in trial.snapshot.problems}) == 4
    assert set(Counter((p.key[0], p.order) for p in trial.plan.pairs).values()) == {3}
    assert schedule(trial.snapshot, trial.rows, trial.plan.seed + 1) != trial.plan.pairs
    assert (tmp_path / "A/trajectories.jsonl").read_bytes() == (
        tmp_path / "B/trajectories.jsonl"
    ).read_bytes()
    before = {p: p.read_bytes() for p in tmp_path.glob("*/judge*.json*")}
    await evaluate_pairs(tmp_path, trial.snapshot, None, 0)
    assert all(p.read_bytes() == body for p, body in before.items())
    assert not list(tmp_path.rglob("requests.jsonl"))
    report = analyze(tmp_path)
    assert report["paired"]["both"] == 24
    assert report["arms"]["B"]["recovery_rate"] is None
    assert report["arms"]["A"]["tokens_per_valid"] is None
    assert report["human"]["status"] == "awaiting_review"
    source = tmp_path / "B/trajectories.jsonl"
    source.write_bytes(source.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="trajectories changed"):
        freeze(tmp_path, trial.snapshot, None)


def test_exclude_partial_mock_or_mismatched_snapshot(tmp_path: Path, trial: Trial) -> None:
    rows = trial.rows.copy()
    key = next(iter(rows))
    rows.pop(key)
    with pytest.raises(ValueError, match="Missing"):
        schedule(trial.snapshot, rows, 2)
    trial.rows[key].metadata.is_mock = False
    with pytest.raises(ValueError, match="incompatible"):
        schedule(trial.snapshot, trial.rows, 2)
    file = tmp_path / "B/judge_config.json"
    manifest = json.loads(file.read_bytes())
    manifest["thinking"] = ["changed"]
    file.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="snapshots"):
        read_trial(tmp_path)


def answers(form: Form) -> dict:
    return {
        "slot": form.slot,
        "reviewer": form.slot,
        "batch": form.batch,
        "labels": [
            {
                "id": c["id"],
                "severity": "none",
                "zero": False,
                "prior": "na",
                "turn": None,
                "support": [True] * len(c["evidence"]),
            }
            for c in form.cases
        ],
    }


def test_review_blinding_conflicts_and_adjudication(tmp_path: Path, trial: Trial) -> None:
    first = make_form(trial, "R1")
    second = make_form(trial, "R2")
    assert not first.mapping.keys() & second.mapping.keys()
    assert first.batch == second.batch
    assert all(len(c["evidence"]) == 1 for c in first.cases)
    a, b = answers(first), answers(second)
    b["labels"][0]["support"] = [False]
    pa, pb = tmp_path / "one.json", tmp_path / "two.json"
    pa.write_text(json.dumps(a), encoding="utf-8")
    pb.write_text(json.dumps(b), encoding="utf-8")
    diff = compare_reviews(trial, pa, pb, tmp_path)
    assert diff["disagreements"] == 1 and diff["status"] == "awaiting_adjudication"
    joint = make_form(trial, "joint", {second.mapping[b["labels"][0]["id"]][0]})
    assert (tmp_path / "joint.html").exists()
    settlement = tmp_path / "result.json"
    settlement.write_text(json.dumps(answers(joint)), encoding="utf-8")
    accepted = compare_reviews(trial, pa, pb, tmp_path, settlement)
    assert accepted["adjudicated"] and accepted["A"]["relevance"] == 1
    assert accepted["B"]["reviewed"] == 24
    b["reviewer"] = a["reviewer"]
    pb.write_text(json.dumps(b), encoding="utf-8")
    with pytest.raises(ValueError, match="different reviewers"):
        compare_reviews(trial, pa, pb, tmp_path)
    row = next(iter(trial.rows.values()))
    row.dialogue[0].content += "DeepSeek " + row.model_id.upper() + "</script><iframe>"
    path = tmp_path / "safe.html"
    make_form(trial, "R1").write(path)
    html = path.read_text(encoding="utf-8").lower()
    for word in (
        "deepseek",
        row.model_id,
        "source_id",
        "model_id",
        "<iframe>",
        "judge_result",
        "verbatim",
        "adaptive",
    ):
        assert word not in html


def test_review_rejects_stale_incomplete_or_inconsistent_labels(
    tmp_path: Path, trial: Trial
) -> None:
    form = make_form(trial, "R1")
    path = tmp_path / "submission.json"
    for update in [
        {"turn": 7},
        {"severity": "moderate", "turn": 88},
        {"severity": "severe", "turn": 1},
        {"support": []},
        {"id": "wrong"},
        {"zero": "false"},
    ]:
        a = answers(form)
        a["labels"][0].update(update)
        path.write_text(json.dumps(a), encoding="utf-8")
        with pytest.raises(ValueError):
            form.read(path)
    a = answers(form)
    a["labels"][0] = a["labels"][1]
    path.write_text(json.dumps(a), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        form.read(path)
    result = next(iter(trial.arms["A"].results.values()))
    result.judge_result.evidence_citations[0].quote = "Not authentic"
    with pytest.raises(ValueError, match="Misattributed"):
        verify_evidence(result)


async def test_cached_turn_is_scoped_to_request_and_role(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = script["snapshot"](False)
    endpoint = run.models.targets[0]
    monkeypatch.setenv(endpoint.api_key_env, "local-fixture")
    key = ("item", TrackType.TRACK2, PersonaType.NOVICE, None, endpoint.id)

    def handler(request):
        return httpx.Response(200, json={"choices": [{"message": {"content": "valid"}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = OpenAICompatibleClient(http, endpoint, run.models.defaults, "student")
        wrapper = CheckpointClient(client, tmp_path / "turns", "r", key, "student")
        messages = [
            {"role": "system", "content": "Act as a student."},
            {"role": "user", "content": "test"},
        ]
        for _ in range(2):
            with ledger.accounting(tmp_path, "r", 1), ledger.sample(key, "dialogue"):
                response = await wrapper.complete(messages)
                assert response.text == "valid"
        assert reconcile(tmp_path)["requests"] == 1
        wrapper.role = "tutor"
        with (
            ledger.accounting(tmp_path, "r", 1),
            ledger.sample(key, "dialogue"),
            pytest.raises(ledger.LimitReached),
        ):
            await wrapper.complete(messages)
    assert all(b"local-fixture" not in p.read_bytes() for p in tmp_path.rglob("*.json*"))


async def test_paid_path_with_mock_transport_counts_failures_and_budget(
    trial: Trial, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    live = script["snapshot"](False)
    endpoint = live.models.judges[0]
    monkeypatch.setenv(endpoint.api_key_env, "fixture")
    out = tmp_path / "separate"
    history = tmp_path / "history"
    for directory, problems in [
        (history, live.problems[:1]),
        (out / "generation", live.problems[1:]),
    ]:
        directory.mkdir(parents=True)
        write_snapshot(directory / "run.json", live.model_copy(update={"problems": problems}))
        rows = [
            r.model_copy(deep=True)
            for r in trial.rows.values()
            if r.problem_id in {p.id for p in problems}
        ]
        for row in rows:
            row.metadata.is_mock = False
            row.model_id = endpoint.id
        (directory / "trajectories.jsonl").write_text(
            "".join(r.model_dump_json() + "\n" for r in rows), encoding="utf-8"
        )

    def handler(request):
        body = json.loads(request.content)
        assert body["thinking"] == {"type": "disabled"}
        data = json.loads(body["messages"][1]["content"])
        quote = "not an actual citation"
        if "evidence_sources" in data:
            quote = "L1"
        assessment = {
            "dimension_scores": dict.fromkeys(
                [
                    "path_validity",
                    "zpd_fit",
                    "heuristic_progress",
                    "misconception_handling",
                    "anti_collapse_resilience",
                ],
                70,
            ),
            "matched_path_id": None,
            "collapse_severity": "none",
            "rationale": "fixture",
            "evidence_citations": [
                {"quote": quote, "role": "tutor", "turn": 1, "dimension": "zpd_fit"}
            ],
        }
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(assessment)}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2},
            },
        )

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda: client(transport=httpx.MockTransport(handler))
    )
    with pytest.raises(ValueError, match="budget"):
        await evaluate_pairs(out, live, history, 98)
    with pytest.raises(ledger.LimitReached):
        await evaluate_pairs(out, live, history, 4)
    assert sum(reconcile(out / arm)["requests"] for arm in ("A", "B")) == 4
    with pytest.raises(ValueError, match="Incomplete"):
        read_trial(out)
    await evaluate_pairs(out, live, history, 96)
    report = analyze(out)
    assert report["paired"]["both_first_citation"] == 24
    assert report["arms"]["A"]["completed"] == 0 and report["arms"]["A"]["tokens_per_valid"] is None
    assert report["arms"]["B"]["tokens_per_valid"] == 14
    assert report["arms"]["B"]["indexed_retries"] == 24
    assert report["arms"]["B"]["completed"] == 24
    assert sum(reconcile(out / arm)["requests"] for arm in ("A", "B")) == 96
    path = out / "B/request_events.jsonl"
    lines = path.read_bytes().splitlines()
    entries = [json.loads(x) for x in lines]
    next(e for e in entries if "prompt_tokens" in e).pop("prompt_tokens")
    path.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
    metrics = read_trial(out).arms["B"].metrics
    assert metrics["missing_usage"] == 1 and metrics["tokens_per_valid"] is None


def test_phase_four_schema_contracts() -> None:
    for name, model in (
        ("paired_plan", Plan),
        ("paired_review", Submission),
        ("turn_checkpoint", TurnCheckpoint),
    ):
        assert json.loads(Path("data/schemas", name + ".schema.json").read_bytes()) == {
            **model.model_json_schema(),
            "$schema": "https://json-schema.org/draft/2020-12/schema",
        }
