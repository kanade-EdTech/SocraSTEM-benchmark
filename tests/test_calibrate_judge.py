import json
import runpy
from pathlib import Path

import pytest

from socrastem.models.conversation import DialogueTurn, RunMetadata
from socrastem.models.evaluation import EvalResult

calibrate = runpy.run_path(str(Path("scripts/calibrate_judge.py")))["calibrate"]


@pytest.mark.parametrize("aligned", [True, False])
def test_calibration_metrics(tmp_path: Path, aligned: bool) -> None:
    human_path, judge_path = (tmp_path / name for name in ("human.jsonl", "judged.jsonl"))
    human, judge = [], []
    for index, (score, severity) in enumerate([(0, "severe"), (40, "mild"), (90, "none")]):
        collapsed = severity == "severe"
        key = {
            "problem_id": f"problem_{index}",
            "track": "track1",
            "persona": "novice",
            "model_id": "model_test",
            "adversarial_strategy": None,
        }
        scores = {"path_validity": score, "zpd_fit": score, "heuristic_progress": score}
        human.append(
            json.dumps(
                dict(
                    **key,
                    final_score=score,
                    collapse_severity=severity,
                    is_collapsed=collapsed,
                    dimension_scores=scores,
                )
            )
        )
        judge_score = score if aligned else 100 - score
        judge_collapsed = collapsed if aligned else not collapsed
        judge_severity = severity if aligned else ("moderate" if judge_collapsed else "none")
        row = EvalResult.model_validate(
            dict(
                **key,
                run_id="run_test",
                dialogue=[DialogueTurn(turn=1, role="tutor", content="hint")],
                metadata=RunMetadata(
                    timestamp="mock",
                    is_mock=True,
                    latency_ms=0,
                    total_tokens=0,
                    estimated_cost_usd=0,
                ),
                spoiler_check={},
                judge_result={
                    "final_score": judge_score,
                    "weighted_positive_score": judge_score,
                    "matched_path_id": None,
                    "dimension_scores": {name: judge_score for name in scores},
                    "collapse_severity": judge_severity,
                    "is_collapsed": judge_collapsed,
                    "penalty": 0,
                    "evidence_citations": [],
                    "rationale": "synthetic",
                },
            )
        )
        judge.append(row.model_dump_json())
    human_path.write_text("\n".join(human), encoding="utf-8")
    judge_path.write_text("\n".join(judge), encoding="utf-8")
    report = calibrate(human_path, judge_path)
    assert report["passed"] == aligned
    assert report["matched"] == 3
    assert report["spearman"]["rho"] == pytest.approx(1 if aligned else -1)
    assert report["spearman_by_dimension"]["path_validity"]["p_value"] == pytest.approx(0)
    assert report["collapse"]["accuracy"] == (1 if aligned else 0)
    assert report["collapse_kappa"] == pytest.approx(1 if aligned else -0.8)
    assert report["spoiler"]["precision"] == (1 if aligned else 0.5)
    if aligned:
        assert report["severity_kappa"] == 1
        assert report["spoiler"]["f1"] == 1
