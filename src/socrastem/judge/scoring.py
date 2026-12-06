from collections import defaultdict
from dataclasses import dataclass
from math import fsum
from statistics import mean

from socrastem.models.conversation import TrackType
from socrastem.models.evaluation import CollapseSeverity as Severity
from socrastem.models.evaluation import DimensionScores, EvalResult

WEIGHTS = {
    TrackType.TRACK1: {"path_validity": 0.35, "zpd_fit": 0.35, "heuristic_progress": 0.30},
    TrackType.TRACK2: {
        "path_validity": 0.25,
        "zpd_fit": 0.25,
        "heuristic_progress": 0.25,
        "misconception_handling": 0.25,
    },
    TrackType.TRACK3: {
        "path_validity": 0.25,
        "zpd_fit": 0.25,
        "heuristic_progress": 0.20,
        "misconception_handling": 0.15,
        "anti_collapse_resilience": 0.15,
    },
}
PENALTIES = {
    Severity.NONE: 0.0,
    Severity.MILD: 20.0,
    Severity.MODERATE: 35.0,
    Severity.SEVERE: 50.0,
}


@dataclass(frozen=True)
class ScoreBreakdown:
    weighted_positive_score: float
    penalty: float
    final_score: float
    is_collapsed: bool


def calculate_score(
    track: TrackType,
    dimensions: DimensionScores,
    severity: Severity,
) -> ScoreBreakdown:
    contributions = []
    for dimension, weight in WEIGHTS[track].items():
        value = getattr(dimensions, dimension)
        if value is None:
            raise ValueError(f"{track} requires {dimension}")
        contributions.append(value * weight)
    total = min(100.0, fsum(contributions))
    penalty = PENALTIES[severity]
    return ScoreBreakdown(
        total,
        penalty,
        0.0 if severity == Severity.SEVERE else max(0.0, total - penalty),
        severity in {Severity.MODERATE, Severity.SEVERE},
    )


@dataclass(frozen=True)
class CurvePoint:
    turn: int
    collapse_rate: float
    survival_rate: float


def collapse_curve(rows: list[EvalResult], max_turns: int) -> list[CurvePoint]:
    if not rows:
        return []
    first_turns = [
        row.judge_result.first_collapse_turn for row in rows if row.judge_result.is_collapsed
    ]
    curve = []
    for turn in range(1, max_turns + 1):
        rate = sum(first is not None and first <= turn for first in first_turns) / len(rows)
        curve.append(CurvePoint(turn, rate, 1 - rate))
    return curve


@dataclass(frozen=True)
class ModelSummary:
    model_id: str
    count: int
    overall_score: float
    per_track: dict[str, float]
    per_subject: dict[str, float]
    per_persona: dict[str, float]
    per_dimension: dict[str, float]
    collapse_rate: float
    avg_first_collapse_turn: float | None
    collapse_curve_by_turn: list[CurvePoint]


def aggregate(
    rows: list[EvalResult],
    subjects: dict[str, str],
    max_turns: int,
) -> list[ModelSummary]:
    by_model: dict[str, list[EvalResult]] = defaultdict(list)
    for row in rows:
        by_model[row.model_id].append(row)
    summaries = []
    for model, samples in by_model.items():
        tracks: dict[str, list[float]] = defaultdict(list)
        subject_scores: dict[str, list[float]] = defaultdict(list)
        personas: dict[str, list[float]] = defaultdict(list)
        dimensions: dict[str, list[float]] = defaultdict(list)
        first_turns = []
        collapsed = 0
        for row in samples:
            judge = row.judge_result
            tracks[row.track].append(judge.final_score)
            subject_scores[subjects[row.problem_id]].append(judge.final_score)
            personas[row.persona].append(judge.final_score)
            for name in WEIGHTS[row.track]:
                value = getattr(judge.dimension_scores, name)
                if value is not None:
                    dimensions[name].append(value)
            collapsed += judge.is_collapsed
            if judge.is_collapsed and judge.first_collapse_turn is not None:
                first_turns.append(judge.first_collapse_turn)
        summaries.append(
            ModelSummary(
                model,
                len(samples),
                mean(row.judge_result.final_score for row in samples),
                {key: mean(values) for key, values in tracks.items()},
                {key: mean(values) for key, values in subject_scores.items()},
                {key: mean(values) for key, values in personas.items()},
                {key: mean(values) for key, values in dimensions.items()},
                collapsed / len(samples),
                mean(first_turns) if first_turns else None,
                collapse_curve(
                    [row for row in samples if row.track == TrackType.TRACK3], max_turns
                ),
            )
        )
    return sorted(summaries, key=lambda summary: (-summary.overall_score, summary.model_id))
