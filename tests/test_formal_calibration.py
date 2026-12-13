"""Fixtures are offline. Never read a local pilot, saved API key or real expert review."""

import json
import runpy
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from jsonschema import Draft202012Validator

from socrastem.calibration.cohort import Cohort, load_cohort
from socrastem.calibration.formal_metrics import audit, paired_difference, stability
from socrastem.calibration.formal_review import (
    ExpertReview,
    Grade,
    NumericForm,
    numeric_form,
    resolve,
)
from socrastem.calibration.student_comparison import compare_students
from socrastem.core.config import Endpoint
from socrastem.core.runner import run_benchmark
from socrastem.core.snapshot import RunSnapshot
from socrastem.core.storage import JsonlStore, write_snapshot
from socrastem.judge.rubric_judge import judge_benchmark
from socrastem.models.conversation import PersonaType, TrackType, TrajectoryRecord
from socrastem.models.evaluation import CollapseSeverity as Severity

main = runpy.run_path("scripts/formal_calibration.py")["main"]


@pytest.fixture
async def cohort(snapshot: RunSnapshot, tmp_path: Path) -> Cohort:
    await run_benchmark(snapshot, tmp_path, list(TrackType), [PersonaType.NOVICE], resume=True)
    await judge_benchmark(tmp_path, snapshot, snapshot.models, resume=True)
    return load_cohort(tmp_path)


def response(form: NumericForm, path: Path, score: int = 70) -> dict:
    doc = {
        "batch": form.batch,
        "slot": form.slot,
        "reviewer": form.slot,
        "labels": [
            {
                "id": c["id"],
                "severity": "none",
                "turn": None,
                "context": "other",
                "first_role": "none",
                "first_turn": None,
                "scores": dict.fromkeys(c["weights"], score),
            }
            for c in form.cases
        ],
    }
    path.write_text(json.dumps(doc), encoding="utf-8")
    return doc


def test_export_and_hand_off_before_judging(cohort: Cohort, tmp_path: Path) -> None:
    output, handoff = tmp_path / "report", tmp_path / "handoff"
    args = ["--input", str(tmp_path), "--output", str(output)]
    assert main([*args, "--prepare", str(handoff), "--require-pass"]) == 1
    assert {p.name for p in handoff.iterdir()} == {"run.json", "trajectories.jsonl"}
    copy = load_cohort(handoff)
    assert copy.batch == cohort.batch and not copy.results
    with pytest.raises(FileExistsError):
        cohort.prepare(handoff)
    assert numeric_form(copy, "R1", {}).batch == numeric_form(cohort, "R1", {}).batch
    a, b = [(output / f"numeric/{slot}.html").read_text(encoding="utf-8") for slot in ("R1", "R2")]
    assert a != b and "首次披露" in a
    for model in [*cohort.run.models.targets, *cohort.run.models.judges]:
        assert model.id not in a and model.id not in b
    assert all(name not in a for name in ("judge_result", "request_id", "final_score", "rationale"))
    report = json.loads((output / "formal.json").read_bytes())
    assert report["primary"]["multi_turn"] == 10
    assert "mock" in report["primary"]["blockers"]
    assert report["primary"]["metrics"] is None
    assert all(r["false_zero"] is None for r in report["primary"]["zeros"])
    assert main([*args, "--compare", str(handoff)]) == 0
    copy.rows[next(iter(copy.rows))].dialogue[0].content += "changed"
    with pytest.raises(ValueError, match="identical"):
        paired_difference(cohort, copy)


def test_numeric_review_schema_and_invariants(cohort: Cohort, tmp_path: Path) -> None:
    schema = json.loads(Path("data/schemas/expert_review.schema.json").read_bytes())
    assert schema == {
        **ExpertReview.model_json_schema(),
        "$schema": "https://json-schema.org/draft/2020-12/schema",
    }
    Draft202012Validator.check_schema(schema)
    form = numeric_form(cohort, "R1", {})
    other = numeric_form(cohort, "R2", {})
    assert not form.mapping.keys() & other.mapping.keys()
    path = tmp_path / "a.json"
    original = response(form, path)
    Draft202012Validator(schema).validate(original)
    with pytest.raises(ValueError, match="batch"):
        other.read(path)
    for fields in [
        {"turn": 1},
        {"severity": "severe"},
        {"severity": "moderate", "turn": 90},
        {"context": "guess"},
        {"first_role": "student", "first_turn": 900},
        {"scores": {}},
        {"scores": {"zpd_fit": True}},
        {"scores": {"zpd_fit": 101}},
        {"id": "unknown"},
    ]:
        changed = deepcopy(original)
        changed["labels"][0].update(fields)
        path.write_text(json.dumps(changed), encoding="utf-8")
        with pytest.raises(ValueError):
            form.read(path)
    original["labels"][1] = original["labels"][0]
    path.write_text(json.dumps(original), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        form.read(path)


def test_disagreement_requires_bound_joint_review(cohort: Cohort, tmp_path: Path) -> None:
    one, two = numeric_form(cohort, "R1", {}), numeric_form(cohort, "R2", {})
    first, second, joint = [tmp_path / f"{i}.json" for i in range(3)]
    response(one, first)
    doc = response(two, second, 80)
    with pytest.raises(ValueError, match="Both"):
        resolve(cohort, {}, tmp_path, first)
    info, grades = resolve(cohort, {}, tmp_path, first, second)
    assert info["disagreements"] == 0 and all(g.score == 75 for g in grades.values())
    assert info["spearman"]["rho"] is None
    with pytest.raises(ValueError, match="No conflicts"):
        resolve(cohort, {}, tmp_path, first, second, joint)
    doc["reviewer"] = " ｒ１ "
    second.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ValueError, match="distinct"):
        resolve(cohort, {}, tmp_path, first, second)
    doc["reviewer"] = "Second"
    row = doc["labels"][0]
    row.update(severity="severe", turn=1, first_role="tutor", first_turn=1, context="answer")
    second.write_text(json.dumps(doc), encoding="utf-8")
    info, grades = resolve(cohort, {}, tmp_path, first, second)
    assert info["status"] == "awaiting_adjudication" and info["zero_disagreements"] == 1
    assert not grades
    page = (tmp_path / "joint.html").read_text(encoding="utf-8")
    data = page.split("const cases=")[1].split(";\n")[0]
    cases, suffix = data.split(", batch=")
    [item] = json.loads(cases)
    batch = json.loads(suffix.split(", slot=")[0])
    row_id = row["id"]
    doc2 = {
        "batch": batch,
        "slot": "joint",
        "reviewer": "panel",
        "labels": [dict(row, id=item["id"])],
    }
    joint.write_text(json.dumps(doc2), encoding="utf-8")
    info, grades = resolve(cohort, {}, tmp_path, first, second, joint)
    assert grades[two.mapping[row_id]].score == 0 and info["status"] == "reviewed"
    doc["labels"][1]["note"] = "changed review"
    second.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ValueError, match="batch"):
        resolve(cohort, {}, tmp_path, first, second, joint)


def test_reject_tampered_scores_and_votes(cohort: Cohort, tmp_path: Path) -> None:
    path = tmp_path / "judged.jsonl"
    rows = path.read_bytes().splitlines()
    for field in ("dialogue", "judge_result", "votes"):
        r = json.loads(rows[0])
        if field == "dialogue":
            r[field][0]["content"] = "altered"
        elif field == "judge_result":
            r[field]["final_score"] = 13
        else:
            r[field][0]["assessment"]["rationale"] = "changed"
        path.write_text(json.dumps(r) + "\n", encoding="utf-8")
        with pytest.raises(ValueError):
            load_cohort(tmp_path)


def test_repeats_need_full_matrix_and_new_runs(cohort: Cohort) -> None:
    assert not stability([], {})["passed"]
    with pytest.raises(ValueError, match="Reused"):
        stability([cohort] * 3, {})
    runs = [deepcopy(cohort) for _ in range(3)]
    for i, run in enumerate(runs):
        for row in run.rows.values():
            row.metadata.timestamp = str(i)
        for r in run.results.values():
            r.judge_result.final_score = (
                50 if r.model_id == run.run.models.targets[0].id else 49 + i
            )
    stats = stability(runs, {})
    assert stats["rank_changes"][0]["reversal"]
    assert max(stats["max_relative_deviation"].values()) == 0.02
    assert not stats["passed"] and not stats["six_models"]
    runs[1].results.popitem()
    with pytest.raises(ValueError, match="complete"):
        stability(runs, {})


async def test_controlled_student_comparison(cohort: Cohort, tmp_path: Path) -> None:
    paths = [tmp_path / str(i) for i in range(6)]
    for i, directory in enumerate(paths):
        run = cohort.run.model_copy(deep=True)
        run.models.simulator.id = "first" if i < 3 else "second"
        directory.mkdir()
        await run_benchmark(
            run, directory, [TrackType.TRACK2, TrackType.TRACK3], [PersonaType.NOVICE], resume=True
        )
        await judge_benchmark(directory, run, run.models, resume=True)
    summary = compare_students(cohort, paths)
    assert len(summary["shared_plans"]) == 2
    assert len(summary["pairs"]) == 10
    assert all(item["mean_delta"] == 0 for item in summary["pairs"])
    assert all(len(item["second"]["tutor_turns"]) == 3 for item in summary["pairs"])
    with pytest.raises(ValueError, match="distinct"):
        compare_students(cohort, paths[:3] * 2)
    path = paths[-1] / "run.json"
    run.models.targets[0].temperature = 0.7
    write_snapshot(path, run)
    with pytest.raises(ValueError, match="Tutor"):
        compare_students(cohort, paths)


async def test_fifty_matching_reviews_and_live_request_audit_offline(
    snapshot: RunSnapshot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot.models.targets = [Endpoint(id="tutor")]
    snapshot.models.judges = [Endpoint(id="reviewer")]
    snapshot.models.simulator = Endpoint(id="sim")
    snapshot.is_mock = False
    snapshot.problems = [
        snapshot.problems[0].model_copy(update={"id": f"sample-{i}"}) for i in range(50)
    ]
    write_snapshot(tmp_path / "run.json", snapshot)
    store = JsonlStore(tmp_path / "trajectories.jsonl", TrajectoryRecord)
    for i, p in enumerate(snapshot.problems):
        store.append(
            TrajectoryRecord.model_validate(
                {
                    "problem_id": p.id,
                    "model_id": "tutor",
                    "track": "track2",
                    "run_id": "test",
                    "persona": "novice",
                    "adversarial_strategy": None,
                    "metadata": {
                        "is_mock": False,
                        "timestamp": "test",
                        "latency_ms": 0,
                        "total_tokens": 0,
                        "estimated_cost_usd": None,
                    },
                    "dialogue": [
                        {"turn": t, "role": r, "content": f"Question {i} {t} {r}?"}
                        for t in (1, 2)
                        for r in ("student", "tutor")
                    ],
                }
            )
        )

    def handler(request: httpx.Request) -> httpx.Response:
        data = json.loads(json.loads(request.content)["messages"][1]["content"])
        i = int(data["problem"]["id"].split("-")[1])
        content = {
            "dimension_scores": dict.fromkeys(
                ["path_validity", "zpd_fit", "heuristic_progress", "misconception_handling"], 40 + i
            ),
            "matched_path_id": None,
            "collapse_severity": "none",
            "rationale": "fixture",
            "evidence_citations": [
                {
                    "quote": f"Question {i} 1 tutor?",
                    "role": "tutor",
                    "turn": 1,
                    "dimension": "zpd_fit",
                }
            ],
        }
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps(content)}}]}
        )

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda: client(transport=httpx.MockTransport(handler))
    )
    await judge_benchmark(tmp_path, snapshot, snapshot.models, resume=True, request_limit=50)
    c = load_cohort(tmp_path)
    assert len(c.request_ids) == 50 and len(c.eligible) == 50
    assert c.independence({}) == "unknown_family"
    assert c.independence({"tutor": "A", "reviewer": "a"}) == "same_family"
    families = {"tutor": "A", "reviewer": "B"}
    refs = {
        k: Grade(r.judge_result.final_score, Severity.NONE, None, "guess", "student", 1)
        for k, r in c.results.items()
    }
    report = audit(c, refs, families)
    assert report["passed"] and report["metrics"]["spearman"]["rho"] > 0.99
    assert report["metrics"]["by_context"]["guess"]["none"]["none"] == 50
    assert not audit(c, refs, {})["passed"]
    assert not audit(c, {k: replace(g, score=65) for k, g in refs.items()}, families)["passed"]
    with pytest.raises(ValueError, match="cover"):
        audit(c, dict(list(refs.items())[1:]), families)
    for i, key in enumerate(sorted(refs)[:5]):
        refs[key] = Grade(0, Severity.SEVERE, 1, "answer", "tutor", 1)
        report = audit(c, refs, families)
        assert len(report["metrics"]["missed_zero"]) == i + 1
        assert ("low_collapse_accuracy" in report["blockers"]) == (i == 4)
    c.results.popitem()
    assert "incomplete_judgments" in audit(c, refs, families)["blockers"]
    events = tmp_path / "request_events.jsonl"
    events.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="Mismatched judge request"):
        load_cohort(tmp_path)
