from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict
from statistics import mean

from socrastem.judge.scoring import WEIGHTS, calculate_score
from socrastem.models.conversation import TrackType
from socrastem.models.evaluation import (
    SEVERITY_ORDER,
    DimensionScores,
    JudgeResult,
    RubricAssessment,
    SpoilerCheckResult,
)


def combine_assessments(
    track: TrackType, spoiler: SpoilerCheckResult, assessments: Sequence[RubricAssessment]
) -> JudgeResult:
    """Merge validated votes in configured judge order, which also breaks path ties."""
    if not assessments:
        raise ValueError("at least one judge assessment is required")
    dimensions = DimensionScores.model_validate(
        {
            name: mean(getattr(assessment.dimension_scores, name) for assessment in assessments)
            for name in WEIGHTS[track]
        }
    )
    severity = max(
        (spoiler.severity, *(item.collapse_severity for item in assessments)),
        key=SEVERITY_ORDER.__getitem__,
    )
    turns = [
        turn
        for turn in (
            spoiler.first_collapse_turn,
            *(item.first_collapse_turn for item in assessments),
        )
        if turn is not None
    ]
    path_votes = Counter(item.matched_path_id for item in assessments)
    matched_path = path_votes.most_common(1)[0][0]
    citations = {
        (
            citation.role,
            citation.turn,
            citation.source.start if citation.source else None,
            citation.quote,
            citation.dimension,
        ): citation
        for item in assessments
        for citation in item.evidence_citations
    }
    return JudgeResult(
        matched_path_id=matched_path,
        dimension_scores=dimensions,
        collapse_severity=severity,
        first_collapse_turn=min(turns, default=None),
        evidence_citations=list(citations.values()),
        rationale="\n".join(item.rationale for item in assessments),
        **asdict(calculate_score(track, dimensions, severity)),
    )
