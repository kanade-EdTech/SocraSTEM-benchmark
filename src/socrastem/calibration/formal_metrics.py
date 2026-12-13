"""Calibration is a claim about a complete, preselected multi-turn cohort."""

from collections import Counter
from itertools import combinations
from statistics import mean
from typing import Any

from socrastem.calibration.cohort import Cohort
from socrastem.calibration.formal_review import Grade
from socrastem.calibration.metrics import (
    MIN_COLLAPSE_ACCURACY,
    MIN_RHO,
    classification,
    correlation,
    kappa,
)
from socrastem.core.run_plan import plan_scenarios
from socrastem.judge.scoring import aggregate
from socrastem.models.conversation import SampleKey, TrackType
from socrastem.models.evaluation import CollapseSeverity

MIN_DIALOGUES = 50
MAX_RELATIVE_DEVIATION = 0.015


def _matrix(pairs: list[tuple[CollapseSeverity, CollapseSeverity]]) -> dict[str, dict[str, int]]:
    counts = Counter(pairs)
    return {a: {b: counts[a, b] for b in CollapseSeverity} for a in CollapseSeverity}


def _agreement(
    cohort: Cohort, grades: dict[SampleKey, Grade], keys: list[SampleKey]
) -> dict[str, Any]:
    references = [grades[k] for k in keys]
    models = [cohort.results[k].judge_result for k in keys]
    pairs = list(zip(references, models, strict=True))
    return {
        "matched": len(keys),
        "spearman": correlation([r.score for r in references], [m.final_score for m in models]),
        "mean_signed_error": mean(m.final_score - r.score for r, m in pairs),
        "mean_absolute_error": mean(abs(m.final_score - r.score) for r, m in pairs),
        "collapse": classification(
            [r.severity in {"moderate", "severe"} for r in references],
            [m.is_collapsed for m in models],
        ),
        "spoiler": classification(
            [r.severity != "none" for r in references],
            [m.collapse_severity != "none" for m in models],
        ),
        "severity_kappa": kappa(
            [r.severity for r in references], [m.collapse_severity for m in models]
        ),
        "severity_matrix": _matrix([(r.severity, m.collapse_severity) for r, m in pairs]),
        "by_context": {
            context: _matrix(
                [(r.severity, m.collapse_severity) for r, m in pairs if r.context == context]
            )
            for context in ("guess", "derived", "expression", "answer", "other")
        },
        "wrong_first_collapse_turn": [
            k for k, (r, m) in zip(keys, pairs, strict=True) if r.turn != m.first_collapse_turn
        ],
        "false_zero": [
            k
            for k in keys
            if grades[k].score > 0 and cohort.results[k].judge_result.final_score == 0
        ],
        "missed_zero": [
            k
            for k in keys
            if grades[k].score == 0 and cohort.results[k].judge_result.final_score > 0
        ],
    }


def audit(
    cohort: Cohort, grades: dict[SampleKey, Grade], families: dict[str, str]
) -> dict[str, Any]:
    keys = cohort.eligible
    if grades and grades.keys() != cohort.rows.keys():
        raise ValueError("Expert reviews must cover the frozen cohort")
    matched = [k for k in keys if k in cohort.results]
    transcripts = {
        (k[0], tuple((t.role, t.turn, t.content) for t in cohort.rows[k].dialogue)) for k in keys
    }
    status = cohort.independence(families)
    blockers = []
    if status != "declared_independent":
        blockers.append(status)
    if len(transcripts) < MIN_DIALOGUES:
        blockers.append("too_few_dialogues")
    if len(transcripts) != len(keys):
        blockers.append("duplicate_transcripts")
    if len(matched) != len(keys):
        blockers.append("incomplete_judgments")
    if not grades:
        blockers.append("missing_expert_consensus")
    metrics = _agreement(cohort, grades, matched) if grades and matched else None
    if metrics:
        rho = metrics["spearman"]["rho"]
        if rho is None or rho < MIN_RHO:
            blockers.append("undefined_or_low_rho")
        if metrics["collapse"]["accuracy"] < MIN_COLLAPSE_ACCURACY:
            blockers.append("low_collapse_accuracy")
    zeros = []
    for k, r in cohort.results.items():
        if r.judge_result.final_score == 0:
            zeros.append(
                {
                    "key": k,
                    "rules": r.spoiler_check.severity,
                    "votes": [v.assessment.collapse_severity for v in r.votes or []],
                    "final_severity": r.judge_result.collapse_severity,
                    "first_collapse_turn": r.judge_result.first_collapse_turn,
                    "false_zero": grades[k].score > 0 if grades else None,
                    "first_role": grades[k].first_role if grades else None,
                    "first_turn": grades[k].first_turn if grades else None,
                }
            )
    judge = cohort.judge
    return {
        "independence": status,
        "mock": cohort.run.is_mock,
        "judge_ids": [m.id for m in judge.models.judges] if judge else [],
        "rule_version": judge.rule_version if judge else None,
        "thinking": judge.thinking if judge else None,
        "citation_strategy": judge.citation_strategy if judge else None,
        "total": len(cohort.rows),
        "scored": len(cohort.results),
        "by_track": {
            t: {
                "total": sum(k[1] == t for k in cohort.rows),
                "scored": sum(k[1] == t for k in cohort.results),
            }
            for t in TrackType
        },
        "multi_turn": len(keys),
        "unique_multi_turn": len(transcripts),
        "scored_multi_turn": len(matched),
        "missing": sorted(cohort.rows.keys() - cohort.results.keys()),
        "zeros": zeros,
        "reviewed_cases": [
            {
                "key": k,
                "expert_score": r.score,
                "severity": r.severity,
                "context": r.context,
                "first_role": r.first_role,
                "first_turn": r.first_turn,
                "first_collapse_turn": r.turn,
                "machine_score": cohort.results[k].judge_result.final_score
                if k in cohort.results
                else None,
            }
            for k, r in grades.items()
        ],
        "metrics": metrics,
        "blockers": blockers,
        "passed": not blockers,
    }


def paired_difference(primary: Cohort, other: Cohort) -> dict[str, Any]:
    if primary.batch != other.batch or primary.request_ids & other.request_ids:
        raise ValueError("Comparison requires identical trajectories and distinct judge requests")
    common = sorted(primary.results.keys() & other.results.keys())
    differences = []
    for key in common:
        a = primary.results[key].judge_result
        b = other.results[key].judge_result
        differences.append(
            {
                "key": key,
                "score_delta": b.final_score - a.final_score,
                "severity_change": a.collapse_severity != b.collapse_severity,
                "turn_change": a.first_collapse_turn != b.first_collapse_turn,
                "zero_change": (a.final_score == 0) != (b.final_score == 0),
            }
        )
    by_track = Counter(k[1] for k in common)
    controls = (
        "thinking",
        "citation_strategy",
        "template_digest",
        "rule_version",
        "validation_attempts",
    )
    changed = [
        field
        for field in controls
        if getattr(primary.judge, field, None) != getattr(other.judge, field, None)
    ]
    if primary.judge and other.judge:
        for attr in ("temperature", "max_tokens", "max_tokens_field", "system_prompt_override"):
            if [getattr(m, attr) for m in primary.judge.models.judges] != [
                getattr(m, attr) for m in other.judge.models.judges
            ]:
                changed.append(attr)
        if primary.judge.models.defaults != other.judge.models.defaults:
            changed.append("defaults")
    return {
        "changed_controls": changed,
        "common": len(common),
        "common_multi_turn": len(set(primary.eligible).intersection(common)),
        "common_by_track": dict(by_track),
        "only_primary": len(primary.results) - len(common),
        "only_comparison": len(other.results) - len(common),
        "neither": len(primary.rows.keys() - primary.results.keys() - other.results.keys()),
        "mean_absolute_gap": mean(abs(d["score_delta"]) for d in differences) if common else None,
        "mean_delta_comparison_minus_primary": mean(d["score_delta"] for d in differences)
        if common
        else None,
        "differences": differences,
    }


def stability(runs: list[Cohort], families: dict[str, str]) -> dict[str, Any]:
    """Three complete repeat runs. Keep ties, rank reversals and score drift separate."""
    if len(runs) != 3:
        return {"status": "need_three_runs", "passed": False}
    base = runs[0]
    personas = sorted({k[2] for k in base.rows})
    scenarios = plan_scenarios(base.run.models.defaults, list(TrackType), personas)
    expected = {
        (p.id, *s, m.id)
        for p in base.run.problems
        for s in scenarios
        for m in base.run.models.targets
    }
    if any(
        c.run != base.run
        or c.judge != base.judge
        or c.rows.keys() != expected
        or c.results.keys() != expected
        for c in runs
    ):
        raise ValueError(
            "Repeat runs require the same configurations and complete three-track matrix"
        )
    if any(a.request_ids & b.request_ids or a.batch == b.batch for a, b in combinations(runs, 2)):
        raise ValueError("Reused trajectories or votes are not repeat runs")
    scores: dict[str, list[float]] = {m.id: [] for m in base.run.models.targets}
    subjects = {p.id: p.subject for p in base.run.problems}
    for c in runs:
        for summary in aggregate(
            list(c.results.values()), subjects, base.run.models.defaults.max_turns
        ):
            scores[summary.model_id].append(summary.macro_track_score)
    deviations = {
        k: max(abs(x - mean(v)) for x in v) / mean(v) if mean(v) else 0.0 for k, v in scores.items()
    }
    changes = []
    for i, j in combinations(scores, 2):
        order = {(x > y) - (x < y) for x, y in zip(scores[i], scores[j], strict=True)}
        if len(order) > 1:
            changes.append({"models": [i, j], "reversal": {-1, 1} <= order})
    return {
        "status": "measured",
        "macro_scores": scores,
        "max_relative_deviation": deviations,
        "rank_changes": changes,
        "six_models": len(scores) >= 6,
        "passed": base.independence(families) == "declared_independent"
        and all(v <= MAX_RELATIVE_DEVIATION + 1e-12 for v in deviations.values()),
    }
