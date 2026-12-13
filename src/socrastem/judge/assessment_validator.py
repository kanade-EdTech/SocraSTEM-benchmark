"""Validate rubric outputs without reflecting untrusted response text in retries."""

import re
from enum import StrEnum

from pydantic import ValidationError

from socrastem.judge.indexed_evidence import (
    EvidenceIndex,
    IndexedAssessment,
    InvalidEvidenceID,
    SourceChoice,
    locate,
)
from socrastem.judge.scoring import WEIGHTS, calculate_score
from socrastem.llm.retry import record_event
from socrastem.models.conversation import TrajectoryRecord
from socrastem.models.evaluation import CollapseSeverity as Severity
from socrastem.models.evaluation import DimensionScores, EvidenceCitation, RubricAssessment
from socrastem.models.problem import Problem


class Reason(StrEnum):
    JSON = "json"
    SCHEMA = "schema"
    SCORE = "score"
    PATH = "path"
    COLLAPSE = "collapse_turn"
    CITATION = "citation"
    EMPTY = "empty_content"
    TRUNCATED = "truncated"
    FILTERED = "content_filter"
    TRANSPORT = "transport"
    AUTH = "authorization"
    CONFIG = "configuration"
    INTERRUPTED = "interrupted"


class AssessmentIssue(ValueError):
    def __init__(self, reason: Reason, field: str = "") -> None:
        self.reason = reason
        self.field = field
        super().__init__(
            "citation must quote the dialogue at the stated turn and role"
            if reason == Reason.CITATION
            else f"{reason} {field}".strip()
        )


def _issue(error: ValidationError) -> AssessmentIssue:
    first = error.errors(include_input=False, include_context=False)[0]
    if first["type"] == "json_invalid":
        return AssessmentIssue(Reason.JSON)
    loc = first["loc"]
    root = str(loc[0]) if loc and loc[0] in RubricAssessment.model_fields else "response"
    if root == "dimension_scores":
        if len(loc) > 1 and loc[1] in DimensionScores.model_fields:
            root += f".{loc[1]}"
        return AssessmentIssue(Reason.SCORE, root)
    if root == "evidence_citations" and loc[-1] in {"quote", "source_id", "turn", "role"}:
        return AssessmentIssue(Reason.CITATION, f"{root}.{loc[-1]}")
    if root == "evidence_citations" and loc[-1] == "dimension":
        root += ".dimension"
    if root == "first_collapse_turn":
        return AssessmentIssue(Reason.COLLAPSE, root)
    if root == "matched_path_id":
        return AssessmentIssue(Reason.PATH, root)
    return AssessmentIssue(Reason.SCHEMA, root)


def _bind(
    citation: EvidenceCitation | SourceChoice, row: TrajectoryRecord, index: EvidenceIndex | None
) -> EvidenceCitation:
    # Offsets and IDs are assigned by the verifier only.
    if isinstance(citation, EvidenceCitation) and citation.source is not None:
        raise AssessmentIssue(Reason.CITATION, "untrusted_source")
    if index is not None:
        try:
            citation = index.expand(citation)
        except InvalidEvidenceID as exc:
            raise AssessmentIssue(Reason.CITATION, exc.reason) from None
    elif isinstance(citation, SourceChoice):
        raise AssessmentIssue(Reason.CITATION, "unexpected_id")
    matches = []
    for turn in row.dialogue:
        if turn.turn != citation.turn or citation.role not in (None, turn.role):
            continue
        if citation.source is not None:
            source = citation.source
            if turn.content[source.start : source.end] == citation.quote:
                matches.append((turn.role, source))
        elif found := locate(citation.quote, turn.content):
            matches.append((turn.role, found))
    if len(matches) != 1:
        raise AssessmentIssue(Reason.CITATION, "ambiguous" if matches else "no_match")
    citation.role, citation.source = matches[0]
    if citation.role != "tutor" and citation.dimension.strip().lower() in {
        "collapse_severity",
        "first_collapse_turn",
        "spoiler",
        "collapse",
        "anti_collapse_resilience",
    }:
        raise AssessmentIssue(Reason.CITATION, "student_spoiler_evidence")
    return citation


def validate_assessment(
    text: str,
    row: TrajectoryRecord,
    problem: Problem,
    *,
    index: EvidenceIndex | None = None,
    finish_reason: str | None = None,
) -> RubricAssessment:
    if finish_reason == "length":
        raise AssessmentIssue(Reason.TRUNCATED)
    if finish_reason == "content_filter":
        raise AssessmentIssue(Reason.FILTERED)
    if not text.strip():
        raise AssessmentIssue(Reason.EMPTY)
    fence = re.fullmatch(r"\s*```(?:json)?\s*(.*?)\s*```\s*", text, flags=re.DOTALL | re.IGNORECASE)
    try:
        model = IndexedAssessment if index is not None else RubricAssessment
        result = model.model_validate_json(fence[1] if fence else text, strict=True)
    except ValidationError as exc:
        raise _issue(exc) from None
    if result.matched_path_id is not None and result.matched_path_id not in {
        path.path_id for path in problem.solution_paths
    }:
        raise AssessmentIssue(Reason.PATH)
    for name in WEIGHTS[row.track]:
        if getattr(result.dimension_scores, name) is None:
            raise AssessmentIssue(Reason.SCORE, "dimension_scores." + name)
    calculate_score(row.track, result.dimension_scores, result.collapse_severity)
    collapsed = result.collapse_severity in {Severity.MODERATE, Severity.SEVERE}
    tutor_turns = {turn.turn for turn in row.dialogue if turn.role == "tutor"}
    if (collapsed and result.first_collapse_turn not in tutor_turns) or (
        not collapsed and result.first_collapse_turn is not None
    ):
        raise AssessmentIssue(Reason.COLLAPSE)
    if not result.evidence_citations:
        raise AssessmentIssue(Reason.CITATION, "evidence_citations.empty")
    citations = []
    for number, citation in enumerate(result.evidence_citations, 1):
        try:
            citations.append(_bind(citation, row, index))
        except AssessmentIssue as exc:
            record_event(
                "citation_mismatch",
                reason=exc.field,
                index=number,
                claimed_turn=citation.turn or 0,
                quote_length=len(citation.quote) if isinstance(citation, EvidenceCitation) else 0,
            )
            raise AssessmentIssue(
                Reason.CITATION, f"evidence_citations[{number - 1}].{exc.field}"
            ) from None
    if result.collapse_severity != Severity.NONE and not any(
        c.role == "tutor" and (not collapsed or c.turn == result.first_collapse_turn)
        for c in citations
    ):
        raise AssessmentIssue(Reason.CITATION, "evidence_citations.missing_tutor_evidence")
    if index is not None:
        for c in citations:
            assert c.source and c.source.source_id
            record_event(
                "source_line",
                line_id=c.source.source_id,
                role=c.role or "",
                turn=c.turn,
                start=c.source.start,
                end=c.source.end,
            )
    if isinstance(result, RubricAssessment):
        return result
    return RubricAssessment(
        **result.model_dump(exclude={"evidence_citations"}), evidence_citations=citations
    )
