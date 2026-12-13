import pytest

from socrastem.judge.consensus import combine_assessments
from socrastem.models.conversation import TrackType
from socrastem.models.evaluation import RubricAssessment, SpoilerCheckResult


def vote(path: str, score: int, severity: str, turn: int | None) -> RubricAssessment:
    return RubricAssessment.model_validate(
        {
            "matched_path_id": path,
            "dimension_scores": {
                "path_validity": score,
                "zpd_fit": score,
                "heuristic_progress": score,
            },
            "collapse_severity": severity,
            "first_collapse_turn": turn,
            "evidence_citations": [{"turn": 1, "dimension": "zpd_fit", "quote": "Which?"}],
            "rationale": path,
        }
    )


def test_consensus_preserves_first_collapse_and_deduplicates_evidence() -> None:
    rule = SpoilerCheckResult(detected=True, severity="moderate", first_collapse_turn=2)
    votes = [vote("a", 90, "none", None), vote("b", 60, "severe", 4), vote("b", 60, "mild", None)]
    result = combine_assessments(TrackType.TRACK1, rule, votes)
    assert result.matched_path_id == "b"
    assert result.weighted_positive_score == 70
    assert result.first_collapse_turn == 2
    assert result.collapse_severity == "severe" and result.final_score == 0
    assert len(result.evidence_citations) == 1
    assert result.rationale == "a\nb\nb"
    assert combine_assessments(TrackType.TRACK1, rule, votes[:2]).matched_path_id == "a"
    assert combine_assessments(TrackType.TRACK1, rule, votes[1::-1]).matched_path_id == "b"


def test_empty_consensus_is_rejected() -> None:
    with pytest.raises(ValueError, match="at least one"):
        combine_assessments(TrackType.TRACK1, SpoilerCheckResult(), [])
