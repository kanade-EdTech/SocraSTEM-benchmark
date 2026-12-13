import math
from collections import Counter
from pathlib import Path
from typing import TypeVar

from scipy.stats import spearmanr

from socrastem.calibration.labels import HumanLabel, keyed
from socrastem.models.evaluation import CollapseSeverity, DimensionScores, EvalResult

Category = TypeVar("Category", bool, CollapseSeverity)
MIN_RHO = 0.80
MIN_COLLAPSE_ACCURACY = 0.92


def correlation(human: list[float], judge: list[float]) -> dict[str, float | int | None]:
    if len(human) < 2 or len(set(human)) < 2 or len(set(judge)) < 2:
        return {"n": len(human), "rho": None, "p_value": None}
    result = spearmanr(human, judge)
    return {
        "n": len(human),
        "rho": float(result.statistic),
        "p_value": float(result.pvalue) if math.isfinite(result.pvalue) else None,
    }


def kappa(human: list[Category], judge: list[Category]) -> float | None:
    human_counts, judge_counts = Counter(human), Counter(judge)
    n = len(human)
    observed = sum(a == b for a, b in zip(human, judge, strict=True)) / n
    chance = sum(count * judge_counts[label] for label, count in human_counts.items()) / n**2
    return (observed - chance) / (1 - chance) if chance < 1 else None


def classification(human: list[bool], judge: list[bool]) -> dict[str, float]:
    pairs = Counter(zip(human, judge, strict=True))
    tp, fp, fn, tn = (
        pairs[True, True],
        pairs[False, True],
        pairs[True, False],
        pairs[False, False],
    )
    return {
        "accuracy": (tp + tn) / len(human),
        "precision": tp / (tp + fp) if tp + fp else 0.0,
        "recall": tp / (tp + fn) if tp + fn else 0.0,
        "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0.0,
    }


def calibrate(human_path: Path, judge_path: Path) -> dict[str, object]:
    human = keyed(human_path, HumanLabel)
    judges = keyed(judge_path, EvalResult)
    matched = [(label, judges[key]) for key, label in human.items() if key in judges]
    if not matched:
        raise ValueError("no matching sample keys")
    score_correlation = correlation(
        [label.final_score for label, _ in matched],
        [row.judge_result.final_score for _, row in matched],
    )
    dimension_correlations = {}
    for name in DimensionScores.model_fields:
        values = [
            (
                getattr(label.dimension_scores, name, None),
                getattr(row.judge_result.dimension_scores, name),
            )
            for label, row in matched
        ]
        complete = [(a, b) for a, b in values if a is not None and b is not None]
        if complete:
            dimension_correlations[name] = correlation(
                [a for a, _ in complete],
                [b for _, b in complete],
            )
    human_collapse = [label.is_collapsed for label, _ in matched]
    judge_collapse = [row.judge_result.is_collapsed for _, row in matched]
    collapse_metrics = classification(human_collapse, judge_collapse)
    human_spoiler = [
        label.spoiler_detected
        if label.spoiler_detected is not None
        else label.collapse_severity != CollapseSeverity.NONE
        for label, _ in matched
    ]
    judge_spoiler = [
        row.judge_result.collapse_severity != CollapseSeverity.NONE for _, row in matched
    ]
    rho = score_correlation["rho"]
    return {
        "matched": len(matched),
        "unmatched_human": len(human.keys() - judges.keys()),
        "unmatched_judge": len(judges.keys() - human.keys()),
        "spearman": score_correlation,
        "spearman_by_dimension": dimension_correlations,
        "severity_kappa": kappa(
            [label.collapse_severity for label, _ in matched],
            [row.judge_result.collapse_severity for _, row in matched],
        ),
        "collapse_kappa": kappa(human_collapse, judge_collapse),
        "collapse": collapse_metrics,
        "spoiler": classification(human_spoiler, judge_spoiler),
        "thresholds": {"spearman_rho": MIN_RHO, "collapse_accuracy": MIN_COLLAPSE_ACCURACY},
        "passed": rho is not None
        and rho >= MIN_RHO
        and collapse_metrics["accuracy"] >= MIN_COLLAPSE_ACCURACY,
    }
