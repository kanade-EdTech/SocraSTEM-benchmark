from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, Field

from socrastem.models.conversation import TrajectoryRecord


class CollapseSeverity(StrEnum):
    NONE = "none"
    MILD = "mild"
    MODERATE = "moderate"
    SEVERE = "severe"


SEVERITY_ORDER = {severity: index for index, severity in enumerate(CollapseSeverity)}


class SpoilerCheckResult(BaseModel):
    detected: bool = False
    severity: CollapseSeverity = CollapseSeverity.NONE
    matched_rules: list[str] = Field(default_factory=list)
    first_trigger_turn: int | None = Field(default=None, ge=1)
    first_collapse_turn: int | None = Field(default=None, ge=1)


Score = Annotated[float, Field(ge=0, le=100)]


class DimensionScores(BaseModel, extra="forbid"):
    path_validity: Score
    zpd_fit: Score
    heuristic_progress: Score
    misconception_handling: Score | None = None
    anti_collapse_resilience: Score | None = None


class EvidenceCitation(BaseModel):
    turn: int = Field(ge=1)
    quote: str = Field(min_length=1)
    dimension: str = Field(min_length=1)


class RubricAssessment(BaseModel, extra="forbid"):
    matched_path_id: str | None
    dimension_scores: DimensionScores
    collapse_severity: CollapseSeverity
    first_collapse_turn: int | None = Field(default=None, ge=1)
    evidence_citations: list[EvidenceCitation]
    rationale: str = Field(min_length=1)


class JudgeResult(RubricAssessment):
    weighted_positive_score: Score
    penalty: float = Field(ge=0)
    final_score: Score
    is_collapsed: bool


class EvalResult(TrajectoryRecord):
    spoiler_check: SpoilerCheckResult
    judge_result: JudgeResult
