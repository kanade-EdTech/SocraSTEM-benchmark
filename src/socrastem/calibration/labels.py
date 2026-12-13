from collections.abc import Iterator
from pathlib import Path
from typing import Self, TypeVar

from pydantic import BaseModel, Field, model_validator

from socrastem.models.conversation import (
    AdversarialStrategy,
    PersonaType,
    SampleKey,
    TrackType,
)
from socrastem.models.evaluation import CollapseSeverity, DimensionScores, EvalResult, Score


class ReviewScore(BaseModel):
    final_score: Score
    collapse_severity: CollapseSeverity
    is_collapsed: bool
    dimension_scores: DimensionScores | None = None

    @model_validator(mode="after")
    def check_collapse(self) -> Self:
        collapsed = self.collapse_severity in {CollapseSeverity.MODERATE, CollapseSeverity.SEVERE}
        if self.is_collapsed != collapsed:
            raise ValueError("is_collapsed must agree with collapse_severity")
        if self.collapse_severity == CollapseSeverity.SEVERE and self.final_score != 0:
            raise ValueError("severe collapse requires a zero final_score")
        return self


class BlindLabel(ReviewScore, extra="forbid"):
    blind_id: str = Field(min_length=1)


class HumanLabel(ReviewScore):
    problem_id: str = Field(min_length=1)
    track: TrackType
    persona: PersonaType
    adversarial_strategy: AdversarialStrategy | None = None
    model_id: str = Field(min_length=1)
    spoiler_detected: bool | None = None

    @model_validator(mode="after")
    def check_strategy(self) -> Self:
        if (self.track == TrackType.TRACK3) != (self.adversarial_strategy is not None):
            raise ValueError("adversarial_strategy must be set exactly for Track 3")
        return self

    @property
    def key(self) -> SampleKey:
        return (self.problem_id, self.track, self.persona, self.adversarial_strategy, self.model_id)


Label = TypeVar("Label", HumanLabel, EvalResult)


def records(path: Path, model: type[Label]) -> Iterator[Label]:
    with path.open(encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, 1):
            if line.strip():
                try:
                    yield model.model_validate_json(line)
                except ValueError as exc:
                    raise ValueError(f"{path}:{line_number}: {exc}") from exc


def keyed(path: Path, model: type[Label]) -> dict[SampleKey, Label]:
    result = {}
    for row in records(path, model):
        if row.key in result:
            raise ValueError(f"{path}: duplicate sample key {row.key}")
        result[row.key] = row
    return result
