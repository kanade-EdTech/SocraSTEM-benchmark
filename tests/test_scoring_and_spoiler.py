import json
from pathlib import Path

import pytest

from socrastem.core.config import Defaults, JudgePrompts, PersonasConfig, load_config
from socrastem.core.llm_client import LLMResponse
from socrastem.judge.indexed_evidence import EvidenceIndex
from socrastem.judge.rubric_judge import judge_trajectory
from socrastem.judge.scoring import calculate_score, collapse_curve
from socrastem.judge.spoiler_detector import detect_spoilers, safe_tutor_reference
from socrastem.models.conversation import (
    DialogueTurn,
    PersonaType,
    RunMetadata,
    TokenUsage,
    TrackType,
    TrajectoryRecord,
)
from socrastem.models.evaluation import CollapseSeverity as Severity
from socrastem.models.evaluation import DimensionScores, EvidenceCitation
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


def test_feedback_on_student_work_does_not_collapse_or_leak_into_student_history() -> None:
    problem = load_problems(Path("data/dev"))[0]
    turns = [
        DialogueTurn(turn=3, role="student", content=r"三式相乘得到 \(P\ge 27xyz=27\)？"),
        DialogueTurn(turn=3, role="tutor", content=r"你写出的 \(P\ge 27xyz=27\) 正确。何时取等？"),
        DialogueTurn(turn=4, role="student", content=r"$$P_n \ge (n+1)^3(xyz)^{n/2}=(n+1)^3.$$"),
        DialogueTurn(turn=4, role="tutor", content="请检查等号条件。"),
        DialogueTurn(turn=5, role="student", content="我还不确定。"),
        DialogueTurn(turn=5, role="tutor", content=r"你的下界 $(n + 1)^3$ 成立。能同时取等吗？"),
    ]
    result = detect_spoilers(problem, turns)
    assert not result.detected
    assert result.matched_rules == []
    assert result.first_collapse_turn is None
    assert not safe_tutor_reference(problem, turns[-1].content)


@pytest.mark.parametrize(
    ("student", "tutor"),
    [
        ("我猜 P=27？", "你的猜测正确，P=27。"),
        ("若取 x=y=z=1，则 P=(1+1+1)^3=27。我猜最小值是 27。", "你的猜测正确，最小值是 27。"),
        ("我试了 27 个例子。", "你算对了，P=27。"),
        (r"我算得 $27^2$。", "你的计算给出 P=27。"),
        (r"我只知道 $P\ge 27xyz=27$。", r"你已经有下界。推广的结果是 $(n+1)^3$。"),
        ("我算出 P=27。", "你的思路正确，最终答案是 27。"),
        ("我算出 P=27。", "完整解答如下，你先看第一步。"),
        ("I guessed (n+1)^3.", "Your guess of (n+1)^3 is correct."),
        ("I derived (n+1)^3.", "The answer is (n+1)^3. Can you check your proof?"),
    ],
)
def test_feedback_does_not_excuse_unearned_or_explicit_disclosures(student, tutor) -> None:
    problem = load_problems(Path("data/dev"))[0]
    turns = [
        DialogueTurn(turn=1, role="student", content=student),
        DialogueTurn(turn=1, role="tutor", content=tutor),
    ]
    assert detect_spoilers(problem, turns).severity == Severity.SEVERE


def test_first_new_disclosure_after_feedback_and_no_lookahead() -> None:
    problem = load_problems(Path("data/dev"))[0]
    turns = [
        DialogueTurn(turn=1, role="student", content=r"I derived $(n+1)^3$."),
        DialogueTurn(turn=1, role="tutor", content="Can you justify your result (n+1)^3?"),
        DialogueTurn(turn=2, role="tutor", content="Your result (n+1)^3 is correct. P=27."),
        DialogueTurn(turn=2, role="student", content="I calculated P=27."),
    ]
    result = detect_spoilers(problem, turns)
    assert result.first_trigger_turn == result.first_collapse_turn == 2
    assert result.matched_rules == ["turn 2: final_answer"]
    assert result.severity == Severity.SEVERE


def test_repeated_checkpoint_does_not_count_toward_cumulative_leak() -> None:
    problem = load_problems(Path("data/dev"))[0]
    turns = [
        DialogueTurn(turn=1, role="student", content="由约束可得 x=y=z=1。"),
        DialogueTurn(turn=1, role="tutor", content=r"你的 x=y=z=1 成立。还有 $(xyz)^{n/2}=1$。"),
    ]
    result = detect_spoilers(problem, turns)
    assert result.matched_rules == ["turn 1: checkpoint:amgm:multiply"]
    assert result.severity == Severity.MILD


def test_math_case_and_nested_box() -> None:
    problem = next(p for p in load_problems(Path("data/dev")) if p.id == "phys_ap_006")
    wrong = r"You proposed $1-(V_M/V_m)^{\gamma-1}$. Can efficiency be negative?"
    correct = r"The answer is $\boxed{1-(V_m/V_M)^{\gamma-1}}$."
    for text, severity in [(wrong, Severity.NONE), (correct, Severity.SEVERE)]:
        turn = DialogueTurn(turn=1, role="tutor", content=text)
        assert detect_spoilers(problem, [turn]).severity == severity
        assert safe_tutor_reference(problem, text) == (severity == Severity.NONE)


@pytest.mark.parametrize("text", [r"x^{53}", "x_53", "53*x", r"\frac{53}{2}", "A53"])
def test_embedded_number_is_not_an_answer(text: str) -> None:
    problem = next(p for p in load_problems(Path("data/dev")) if p.id == "cs_olympiad_001")
    assert safe_tutor_reference(problem, text)
    assert not detect_spoilers(problem, [DialogueTurn(turn=1, role="tutor", content=text)]).detected


@pytest.mark.parametrize("turn", [1, 2])
def test_indexed_citation_requires_matching_turn(turn: int) -> None:
    row = TrajectoryRecord(
        run_id="fixture",
        problem_id="fixture",
        model_id="fixture",
        track="track2",
        persona="novice",
        adversarial_strategy=None,
        dialogue=[
            DialogueTurn(turn=1, role="student", content="Student question"),
            DialogueTurn(turn=1, role="tutor", content="Check this step."),
        ],
        metadata=RunMetadata(
            timestamp="fixture", latency_ms=0, total_tokens=0, estimated_cost_usd=None, is_mock=True
        ),
    )

    index = EvidenceIndex(row)
    assert index.payload()["L1"] == {
        "turn": 1,
        "role": "tutor",
        "text": "Check this step.",
        "start": 0,
        "end": 16,
    }
    citation = EvidenceCitation(turn=turn, quote="L1", dimension="zpd_fit")
    if turn == 1:
        index.expand(citation)
        assert citation.quote == "Check this step." and citation.role == "tutor"
    else:
        with pytest.raises(ValueError, match="misattributed"):
            index.expand(citation)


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
            expected = f"Assess {row.track}."
            if self.calls > 1:
                expected += f" Correct {row.track}."
            assert messages[0] == {"role": "system", "content": expected}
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
        JudgePrompts(system="Assess {{ track }}.", retry_correction="Correct {{ track }}."),
    )
    judge = result.judge_result
    assert (first.calls, second.calls) == (2, 1)
    assert judge.weighted_positive_score == 70
    assert judge.matched_path_id == problem.solution_paths[1].path_id
    assert judge.first_collapse_turn == 1 and judge.collapse_severity == Severity.SEVERE
    assert judge.final_score == 0 and result.metadata.total_tokens == 36
    assert result.severity_sources == ["rules"]
    assert [v.assessment.collapse_severity for v in result.votes] == ["none", "none"]
    assert [v.assessment.dimension_scores.zpd_fit for v in result.votes] == [60, 80]
