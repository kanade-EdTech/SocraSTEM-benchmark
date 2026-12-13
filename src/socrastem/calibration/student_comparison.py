"""Paired, descriptive comparison with a single shared planning track."""

from collections import defaultdict
from itertools import combinations
from pathlib import Path
from statistics import mean, pstdev
from typing import Any, Literal

from pydantic import BaseModel

from socrastem.calibration.cohort import Cohort, load_cohort
from socrastem.core.run_plan import plan_scenarios
from socrastem.models.conversation import SampleKey, TrackType


class _HistoryEvent(BaseModel):
    event: str
    run_id: str
    key: SampleKey
    turn: int | None = None
    role: str | None = None
    action: Literal["neutral", "partial"] | None = None


def _changes(directory: Path, cohort: Cohort) -> dict[SampleKey, int] | None:
    path = directory / "student_events.jsonl"
    if not path.exists():
        return None
    changes: dict[SampleKey, set[tuple[int, str]]] = defaultdict(set)
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            item = _HistoryEvent.model_validate_json(line)
            if item.event != "student_history_filtered":
                continue
            row = cohort.rows.get(item.key)
            if (
                not row
                or row.run_id != item.run_id
                or not item.turn
                or not item.role
                or not item.action
            ):
                raise ValueError("Unmatched student history event")
            changes[item.key].add((item.turn, item.role))
    return {k: len(items) for k, items in changes.items()}


def _controls(c: Cohort) -> tuple[object, ...]:
    if not c.judge or c.run.for_execution() != c.run:
        raise ValueError("Missing judge or unverifiable run destination")
    # Judge snapshots retain the full model configuration, including unused student fields.
    run = c.run.model_dump(exclude={"destination_digest": True, "models": {"simulator"}})
    judge = c.judge.model_dump(exclude={"models": {"simulator"}})
    sim = c.run.models.simulator
    return run, judge, sim.temperature, sim.max_tokens, sim.system_prompt_override


def compare_students(planning: Cohort, directories: list[Path]) -> dict[str, Any]:
    if len(directories) != 6:
        raise ValueError("Two students with three runs each are required")
    runs = [load_cohort(p) for p in directories]
    controls = _controls(planning)
    if any(_controls(c) != controls for c in runs):
        raise ValueError("Tutor, judge, prompts, student settings or dataset changed")
    # Separate deterministic Mock runs have identical transcripts and epoch timestamps.
    if len({p.resolve() for p in directories}) != 6 or (
        not planning.run.is_mock
        and any(
            a.batch == b.batch or a.request_ids & b.request_ids for a, b in combinations(runs, 2)
        )
    ):
        raise ValueError("Student runs must be distinct")
    students = [c.run.models.simulator for c in runs]
    if students != [students[0]] * 3 + [students[3]] * 3:
        raise ValueError("Student configuration changed between repeats")
    if (
        students[0].id == students[3].id
        if planning.run.is_mock
        else students[0].destination()[1].casefold() == students[3].destination()[1].casefold()
    ):
        raise ValueError("Two different student models are required")
    personas = sorted({k[2] for k in runs[0].rows})
    models = planning.run.models
    scenarios = plan_scenarios(models.defaults, [TrackType.TRACK2, TrackType.TRACK3], personas)
    expected = {
        (p.id, *s, m.id) for p in planning.run.problems for s in scenarios for m in models.targets
    }
    first = {(k[0], TrackType.TRACK1, k[2], None, k[4]) for k in expected}
    if not first <= planning.results.keys() or any(
        c.rows.keys() != expected or c.results.keys() != expected for c in runs
    ):
        raise ValueError("Expected one shared plan and six complete Track 2/3 matrices")
    logs = [_changes(d, c) for d, c in zip(directories, runs, strict=True)]
    cases = []
    for k in sorted(expected):
        groups = []
        for start in (0, 3):
            group = runs[start : start + 3]
            scores = [c.results[k].judge_result.final_score for c in group]
            dialogues = [c.rows[k].dialogue for c in group]
            groups.append(
                {
                    "scores": scores,
                    "mean": mean(scores),
                    "std": pstdev(scores),
                    "tutor_turns": [sum(t.role == "tutor" for t in d) for d in dialogues],
                    "early_stop": [
                        d[-1].turn < models.defaults.max_turns or d[-1].role == "student"
                        for d in dialogues
                    ],
                    "filtered_turns": [
                        log.get(k, 0) if log is not None else None
                        for log in logs[start : start + 3]
                    ],
                }
            )
        cases.append(
            {
                "key": k,
                "first": groups[0],
                "second": groups[1],
                "mean_delta": groups[1]["mean"] - groups[0]["mean"],
            }
        )
    return {
        "mock": planning.run.is_mock,
        "students": [students[0].id, students[3].id],
        "shared_plans": [
            {"key": k, "score": planning.results[k].judge_result.final_score} for k in sorted(first)
        ],
        "pairs": cases,
    }
