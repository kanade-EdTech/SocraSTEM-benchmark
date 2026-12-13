"""Bind evidence to an exact half-open character range within a speaker's turn."""

import re
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field
from pydantic.json_schema import SkipJsonSchema

from socrastem.core.latex import latex_error
from socrastem.models.conversation import DialogueTurn, TrajectoryRecord
from socrastem.models.evaluation import AssessmentData, EvidenceCitation, EvidenceRange


class SourceChoice(BaseModel, extra="forbid"):
    source_id: str = Field(min_length=1)
    dimension: str = Field(min_length=1)
    # Some older templates request these. Check them if supplied, never solicit them.
    turn: SkipJsonSchema[int | None] = Field(None, ge=1)
    role: SkipJsonSchema[Literal["student", "tutor"] | None] = None


class IndexedAssessment(AssessmentData[SourceChoice | SkipJsonSchema[EvidenceCitation]]):
    """Advertise ID selection only. Legacy quote-as-ID replies still require a turn."""


@dataclass(frozen=True)
class Span:
    role: Literal["student", "tutor"]
    turn: int
    start: int
    end: int
    text: str


def _spans(turn: DialogueTurn) -> Iterator[Span]:
    text = turn.content
    offset = 0
    block = None
    for line in text.splitlines(keepends=True):
        start = offset + len(line) - len(line.lstrip())
        end = offset + len(line.rstrip())
        offset += len(line)
        if start >= end:
            continue
        yield Span(turn.role, turn.turn, start, end, text[start:end])
        if block is None:
            if latex_error(text[start:end]):
                block = start
        elif not latex_error(text[block:end]):
            yield Span(turn.role, turn.turn, block, end, text[block:end])
            block = None


class InvalidEvidenceID(ValueError):
    def __init__(self, reason: Literal["unknown_id", "wrong_turn", "wrong_role"]) -> None:
        self.reason = reason
        super().__init__("Unknown or misattributed evidence ID")


class EvidenceIndex:
    def __init__(self, row: TrajectoryRecord, *, include_fragments: bool = False) -> None:
        self.sources: dict[str, Span] = {}
        self.identifiers: dict[tuple[str, int, int, int], str] = {}
        self._turns: list[tuple[DialogueTurn, list[str]]] = []
        self._archive = include_fragments
        counts: dict[str, int] = {}
        for turn in row.dialogue:
            parts: list[tuple[str, Span]] = []
            for span in _spans(turn):
                # Preserve the original L1..Ln mapping for historical teacher lines.
                if "\n" in span.text or "\r" in span.text:
                    prefix = "M"
                elif span.role == "student":
                    prefix = "S"
                else:
                    prefix = "L" if len(span.text) >= 4 else "T"
                counts[prefix] = counts.get(prefix, 0) + 1
                identifier = f"{prefix}{counts[prefix]}"
                # A closed formula supersedes its individual lines. Count them first
                # so the remaining identifiers still match historical source logs.
                if prefix == "M" and not include_fragments:
                    while parts and parts[-1][1].start >= span.start:
                        parts.pop()
                parts.append((identifier, span))
            self._turns.append((turn, [name for name, _ in parts]))
            for identifier, span in parts:
                key = (span.role, span.turn, span.start, span.end)
                if key in self.identifiers:
                    raise ValueError("Duplicate speaker/turn range in trajectory")
                self.identifiers[key] = identifier
                self.sources[identifier] = span

    def payload(self) -> dict[str, dict[str, str | int]]:
        """Full position table for local audits only."""
        return {key: asdict(span) for key, span in self.sources.items()}

    def transcript(self) -> list[dict[str, Any]]:
        """Each character occurs in exactly one segment, including original whitespace."""
        if self._archive:
            raise ValueError("Overlapping archival fragments cannot be sent to a judge")
        turns = []
        for turn, names in self._turns:
            boundaries = [0, *(self.sources[k].start for k in names[1:]), len(turn.content)]
            lines = {
                name: turn.content[boundaries[i] : boundaries[i + 1]]
                for i, name in enumerate(names)
            }
            item = turn.model_dump(mode="json", exclude={"token_usage", "content"})
            item["lines"] = lines
            if not names:
                item["content"] = turn.content
            turns.append(item)
        return turns

    def expand(self, citation: EvidenceCitation | SourceChoice) -> EvidenceCitation:
        identifier = citation.source_id if isinstance(citation, SourceChoice) else citation.quote
        span = self.sources.get(identifier)
        if span is None:
            raise InvalidEvidenceID("unknown_id")
        if citation.turn not in (None, span.turn):
            raise InvalidEvidenceID("wrong_turn")
        if citation.role not in (None, span.role):
            raise InvalidEvidenceID("wrong_role")
        if isinstance(citation, SourceChoice):
            citation = EvidenceCitation(
                turn=span.turn, dimension=citation.dimension, quote=span.text
            )
        citation.quote = span.text
        citation.role = span.role
        citation.source = EvidenceRange(start=span.start, end=span.end, source_id=identifier)
        return citation


def locate(quote: str, text: str) -> EvidenceRange | None:
    """Exact match first, then allow only differences in whitespace."""
    if not quote.strip():
        return None
    start = text.find(quote)
    if start >= 0:
        return EvidenceRange(start=start, end=start + len(quote))
    pattern = r"\s+".join(re.escape(word) for word in quote.split())
    match = re.search(pattern, text)
    return EvidenceRange(start=match.start(), end=match.end()) if match else None
