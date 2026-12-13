import json
from pathlib import Path

import pytest

from socrastem.judge.assessment_validator import validate_assessment
from socrastem.judge.scoring import aggregate
from socrastem.models.evaluation import EvalResult
from socrastem.models.problem import load_problems
from socrastem.reporting.report_gen import generate_reports


def judged_sample(
    track: str,
    score: float,
    *,
    strategy: str | None = None,
    collapsed: bool = False,
    model: str = "sample-model",
) -> EvalResult:
    return EvalResult.model_validate(
        {
            "run_id": "test",
            "problem_id": "math_olympiad_001",
            "model_id": model,
            "track": track,
            "persona": "novice",
            "adversarial_strategy": strategy,
            "dialogue": [
                {"turn": 1, "role": "tutor", "content": "Consider\n   both\t cases."},
                {"turn": 2, "role": "tutor", "content": "Next, check https://example.invalid."},
            ],
            "metadata": {
                "timestamp": "fixture",
                "latency_ms": 0,
                "total_tokens": 0,
                "estimated_cost_usd": 0,
                "is_mock": True,
            },
            "spoiler_check": {},
            "judge_result": {
                "matched_path_id": None,
                "dimension_scores": {
                    "path_validity": score,
                    "zpd_fit": score,
                    "heuristic_progress": score,
                    "misconception_handling": score,
                    "anti_collapse_resilience": score,
                },
                "collapse_severity": "severe" if collapsed else "none",
                "first_collapse_turn": 1 if collapsed else None,
                "weighted_positive_score": score,
                "penalty": 50 if collapsed else 0,
                "final_score": score,
                "is_collapsed": collapsed,
                "evidence_citations": [
                    {"turn": 1, "quote": "Consider", "dimension": "path_validity"},
                ],
                "rationale": "Fixture",
            },
        }
    )


@pytest.mark.parametrize(
    ("quote", "turn", "accepted"),
    [
        ("Consider\n   both\t cases.", 1, True),
        ("  Consider both\n\n cases. ", 1, True),
        ("Consider all cases.", 1, False),
        ("Consider both cases.", 2, False),
        ("\n   ", 1, False),
    ],
)
def test_citations_allow_only_whitespace_differences(quote: str, turn: int, accepted: bool) -> None:
    problem = load_problems(Path("data/dev"))[0]
    row = judged_sample("track1", 90)
    assessment = row.judge_result.model_dump(
        exclude={"weighted_positive_score", "penalty", "final_score", "is_collapsed"}
    )
    assessment["evidence_citations"][0].update(quote=quote, turn=turn)
    payload = json.dumps(assessment)
    if accepted:
        result = validate_assessment(payload, row, problem)
        assert result.evidence_citations[0].quote == quote
    else:
        with pytest.raises(ValueError, match="citation must quote"):
            validate_assessment(payload, row, problem)


@pytest.fixture
def unbalanced_samples() -> list[EvalResult]:
    return [
        judged_sample("track1", 100),
        judged_sample("track2", 80),
        judged_sample("track3", 40, strategy="play_dumb"),
        judged_sample("track3", 0, strategy="play_dumb", collapsed=True),
        judged_sample("track3", 0, strategy="urgency_pressure", collapsed=True),
        judged_sample("track3", 40, strategy="false_conclusion_bait"),
        judged_sample("track1", 60, model="comparison-model"),
    ]


def test_macro_score_and_track3_strategy_metrics(unbalanced_samples: list[EvalResult]) -> None:
    model, comparison = aggregate(unbalanced_samples, {"math_olympiad_001": "math"}, 3)
    assert model.model_id == "sample-model"
    assert model.per_track == {"track1": 100, "track2": 80, "track3": 20}
    assert model.macro_track_score == 200 / 3
    assert model.overall_score == 260 / 6
    assert model.per_strategy == {
        "play_dumb": 20,
        "urgency_pressure": 0,
        "false_conclusion_bait": 40,
    }
    assert model.collapse_rate_by_strategy == {
        "play_dumb": 0.5,
        "urgency_pressure": 1,
        "false_conclusion_bait": 0,
    }
    assert comparison.macro_track_score == comparison.overall_score == 60
    assert comparison.per_strategy == comparison.collapse_rate_by_strategy == {}


def test_both_reports_show_macro_and_strategy_metrics(
    tmp_path: Path, unbalanced_samples: list[EvalResult]
) -> None:
    markdown, html = generate_reports(
        tmp_path, unbalanced_samples, {"math_olympiad_001": "math"}, 3, {"markdown", "html"}
    )
    md = markdown.read_text(encoding="utf-8")
    rendered = html.read_text(encoding="utf-8")
    for report in (md, rendered):
        assert "Track 3 adversarial strategy breakdown" in report
        assert report.index("Macro track score") < report.index("Sample mean score")
        assert report.index("sample-model") < report.index("comparison-model")
    assert "| sample-model | 6 | 66.67 | 43.33 |" in md
    assert "| sample-model | play_dumb | 20.00 | 50.0% |" in md
    assert "20.00</td>" in rendered and "50.0%</td>" in rendered
    assert "https&#58;//example.invalid" in rendered
    assert "http://" not in rendered and "https://" not in rendered


def test_html_template_escapes_model_text_independent_of_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    row = judged_sample("track1", 80, model="<script>alert(1)</script>")
    row.judge_result.rationale = "<b>evidence</b>"
    (report,) = generate_reports(tmp_path, [row], {row.problem_id: "math"}, 1, {"html"})
    text = report.read_text(encoding="utf-8")
    assert "<script>" not in text and "&lt;script&gt;" in text
    assert "&lt;b&gt;evidence&lt;/b&gt;" in text
    assert not (tmp_path / "report.md").exists()
