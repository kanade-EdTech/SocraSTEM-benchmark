import argparse
import json
import math
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, Field
from rich.console import Console
from scipy.stats import spearmanr

from socrastem.models.conversation import (
    AdversarialStrategy,
    PersonaType,
    SampleKey,
    TrackType,
)
from socrastem.models.evaluation import CollapseSeverity, DimensionScores, EvalResult, Score


class HumanLabel(BaseModel):
    problem_id: str = Field(min_length=1)
    track: TrackType
    persona: PersonaType
    adversarial_strategy: AdversarialStrategy | None = None
    model_id: str = Field(min_length=1)
    final_score: Score
    collapse_severity: CollapseSeverity
    is_collapsed: bool
    spoiler_detected: bool | None = None
    dimension_scores: DimensionScores | None = None

    @property
    def key(self) -> SampleKey:
        return (self.problem_id, self.track, self.persona, self.adversarial_strategy, self.model_id)


Label = TypeVar("Label", HumanLabel, EvalResult)
Category = TypeVar("Category", bool, CollapseSeverity)


def records(path: Path, model: type[Label]) -> Iterator[Label]:
    with path.open(encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, 1):
            if line.strip():
                try:
                    yield model.model_validate_json(line)
                except ValueError as exc:
                    raise ValueError(f"{path}:{line_number}: {exc}") from exc


def keyed(path: Path, model: type[Label]) -> dict[SampleKey, Label]:
    result = {}
    for row in records(path, model):
        if row.key in result:
            raise ValueError(f"{path}: duplicate sample key {row.key}")
        result[row.key] = row
    return result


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
        "thresholds": {"spearman_rho": 0.8, "collapse_accuracy": 0.92},
        "passed": rho is not None and rho >= 0.8 and collapse_metrics["accuracy"] >= 0.92,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare independent human and judge labels.")
    parser.add_argument("--human", required=True, type=Path, help="Flat JSONL human labels.")
    parser.add_argument("--judge", required=True, type=Path, help="SocraSTEM judged.jsonl.")
    parser.add_argument("--output", type=Path, help="Also save the metrics as JSON.")
    args = parser.parse_args()
    try:
        result = calibrate(args.human, args.judge)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    content = json.dumps(result, indent=2, allow_nan=False)
    print(content)
    if args.output:
        args.output.write_text(content + "\n", encoding="utf-8")
    status = "[green]PASS[/green]" if result["passed"] else "[red]FAIL[/red]"
    Console(stderr=True).print(
        f"{status} · {result['matched']} matched samples · "
        "required Spearman rho ≥ 0.80 and collapse accuracy ≥ 92%"
    )
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
