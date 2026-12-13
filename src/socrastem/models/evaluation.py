from enum import StrEnum
from typing import Annotated, Generic, Literal, TypeVar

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


class EvidenceRange(BaseModel, extra="forbid"):
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    source_id: str | None = None


class EvidenceCitation(BaseModel, extra="forbid"):
    turn: int = Field(ge=1)
    quote: str = Field(min_length=1)
    dimension: str = Field(min_length=1)
    role: Literal["student", "tutor"] | None = None
    source: EvidenceRange | None = None


CitationT = TypeVar("CitationT")


class AssessmentData(BaseModel, Generic[CitationT], extra="forbid"):
    matched_path_id: str | None
    dimension_scores: DimensionScores
    collapse_severity: CollapseSeverity
    first_collapse_turn: int | None = Field(default=None, ge=1)
    evidence_citations: list[CitationT]
    rationale: str = Field(min_length=1)


class RubricAssessment(AssessmentData[EvidenceCitation]):
    pass


class JudgeResult(RubricAssessment):
    weighted_positive_score: Score
    penalty: float = Field(ge=0)
    final_score: Score
    is_collapsed: bool


class JudgeVote(BaseModel, extra="forbid"):
    judge_id: str
    request_id: str | None = None
    assessment: RubricAssessment


class EvalResult(TrajectoryRecord):
    votes: list[JudgeVote] | None = None
    severity_sources: list[str] | None = None
    spoiler_check: SpoilerCheckResult
    judge_result: JudgeResult
