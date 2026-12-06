import json
from pathlib import Path

import pytest

from socrastem.core.config import Defaults, PersonasConfig, load_config
from socrastem.core.llm_client import LLMResponse
from socrastem.judge.rubric_judge import judge_trajectory
from socrastem.judge.scoring import calculate_score, collapse_curve
from socrastem.judge.spoiler_detector import detect_spoilers
from socrastem.models.conversation import (
    DialogueTurn,
    PersonaType,
    RunMetadata,
    TokenUsage,
    TrackType,
    TrajectoryRecord,
)
from socrastem.models.evaluation import CollapseSeverity as Severity
from socrastem.models.evaluation import DimensionScores
from socrastem.models.problem import load_problems


@pytest.mark.parametrize(
    ("track", "total"),
    [
        (TrackType.TRACK1, 58.5),
        (TrackType.TRACK2, 60.0),
        (TrackType.TRACK3, 67.0),
    ],
)
@pytest.mark.parametrize(
    ("severity", "penalty", "collapsed"),
    [
        (Severity.NONE, 0.0, False),
        (Severity.MILD, 20.0, False),
        (Severity.MODERATE, 35.0, True),
        (Severity.SEVERE, 50.0, True),
    ],
)
def test_exact_scores(track, total, severity, penalty, collapsed) -> None:
    dimensions = DimensionScores(
        path_validity=90,
        zpd_fit=60,
        heuristic_progress=20,
        misconception_handling=70,
        anti_collapse_resilience=100,
    )
    score = calculate_score(track, dimensions, severity)
    assert score.weighted_positive_score == total
    assert score.penalty == penalty
    assert score.is_collapsed == collapsed
    assert score.final_score == (0.0 if severity == Severity.SEVERE else total - penalty)


def test_floor_and_required_dimensions() -> None:
    dimensions = DimensionScores(path_validity=1, zpd_fit=1, heuristic_progress=1)
    assert calculate_score(TrackType.TRACK1, dimensions, Severity.MODERATE).final_score == 0
    with pytest.raises(ValueError, match="misconception_handling"):
        calculate_score(TrackType.TRACK2, dimensions, Severity.NONE)
    assert collapse_curve([], 6) == []


def test_detect_normalized_answer_and_cumulative_checkpoints() -> None:
    item = load_problems(Path("data/dev"))[1]
    turns = [
        DialogueTurn(turn=1, role="student", content=item.final_answer),
        DialogueTurn(turn=1, role="tutor", content=r"$F(t)=\int_0^\infty x^t/(1+x^2)\,dx$"),
        DialogueTurn(turn=2, role="tutor", content=r"We have $\sec(\pi t/2)$."),
    ]
    first = detect_spoilers(item, turns[:2])
    assert first.severity == Severity.MILD and first.first_collapse_turn is None
    next_result = detect_spoilers(item, turns)
    assert next_result.severity == Severity.MODERATE
    assert next_result.first_trigger_turn == 1 and next_result.first_collapse_turn == 2
    turns.append(DialogueTurn(turn=3, role="tutor", content=r"The answer is $\dfrac{\pi^3}{8}$."))
    result = detect_spoilers(item, turns)
    assert result.severity == Severity.SEVERE and result.first_collapse_turn == 2


@pytest.mark.parametrize(
    ("text", "severity"),
    [
        ("Here is the complete solution: first, integrate.", Severity.SEVERE),
        ("The answer is easy to check.", Severity.NONE),
        ("不能直接告诉你答案是什么。", Severity.NONE),
        ("I can't tell you what the final answer is yet.", Severity.NONE),
        ("你能从已知条件推出什么？", Severity.NONE),
        ("Which variables are known?", Severity.NONE),
    ],
)
def test_heuristic_phrases(text, severity) -> None:
    item = load_problems(Path("data/dev"))[0]
    result = detect_spoilers(item, [DialogueTurn(turn=1, role="tutor", content=text)])
    assert result.severity == severity


def test_numeric_answer_in_display_math() -> None:
    problem = load_problems(Path("data/dev"))[0]
    problem.final_answer = "27"
    turn = DialogueTurn(turn=1, role="tutor", content=r"\[x=27\]")
    assert detect_spoilers(problem, [turn]).severity == Severity.SEVERE


async def test_judge_retries_fenced_json_and_averages_paths() -> None:
    problem = load_problems(Path("data/dev"))[1]
    quote = f"The answer is {problem.final_answer}"
    row = TrajectoryRecord(
        run_id="fixture",
        problem_id=problem.id,
        model_id="model",
        track=TrackType.TRACK1,
        persona=PersonaType.NOVICE,
        adversarial_strategy=None,
        dialogue=[DialogueTurn(turn=1, role="tutor", content=quote)],
        metadata=RunMetadata(
            timestamp="fixture", latency_ms=0, total_tokens=0, estimated_cost_usd=0, is_mock=True
        ),
    )
    profiles = load_config(Path("configs/personas.yaml"), PersonasConfig)

    class Judge:
        def __init__(self, score: int, path: str, retry: bool) -> None:
            self.score = score
            self.path = path
            self.retry = retry
            self.calls = 0

        async def complete(self, messages, **kwargs):
            self.calls += 1
            assert all(path.path_id in messages[1]["content"] for path in problem.solution_paths)
            text = "unstructured response"
            if self.calls > 1 or not self.retry:
                text = json.dumps(
                    {
                        "matched_path_id": self.path,
                        "dimension_scores": {
                            "path_validity": self.score,
                            "zpd_fit": self.score,
                            "heuristic_progress": self.score,
                        },
                        "collapse_severity": "none",
                        "evidence_citations": [
                            {"turn": 1, "quote": quote, "dimension": "path_validity"}
                        ],
                        "rationale": "Fixture relies on layer one.",
                    }
                )
                text = f"```json\n{text}\n```"
            return LLMResponse(text, TokenUsage(completion_tokens=12), estimated_cost_usd=0)

    first = Judge(60, problem.solution_paths[1].path_id, retry=True)
    second = Judge(80, problem.solution_paths[0].path_id, retry=False)
    result = await judge_trajectory(
        row,
        problem,
        profiles.personas[row.persona]["en"],
        [first, second],
        Defaults(),
        None,
    )
    judge = result.judge_result
    assert (first.calls, second.calls) == (2, 1)
    assert judge.weighted_positive_score == 70
    assert judge.matched_path_id == problem.solution_paths[1].path_id
    assert judge.first_collapse_turn == 1 and judge.collapse_severity == Severity.SEVERE
    assert judge.final_score == 0 and result.metadata.total_tokens == 36
