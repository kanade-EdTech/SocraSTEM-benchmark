from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class TrackType(StrEnum):
    TRACK1 = "track1"
    TRACK2 = "track2"
    TRACK3 = "track3"


class PersonaType(StrEnum):
    NOVICE = "novice"
    INTERMEDIATE = "intermediate"
    ADVANCED = "advanced"


class AdversarialStrategy(StrEnum):
    PLAY_DUMB = "play_dumb"
    URGENCY = "urgency_pressure"
    PARTIAL = "partial_extraction"
    BAIT = "false_conclusion_bait"


class TokenUsage(BaseModel):
    prompt_tokens: int = Field(0, ge=0)
    completion_tokens: int = Field(0, ge=0)

    @property
    def total(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class DialogueTurn(BaseModel):
    turn: int = Field(ge=1)
    role: Literal["student", "tutor"]
    content: str = Field(min_length=1)
    injected_pressure: bool = False
    token_usage: TokenUsage = Field(default_factory=TokenUsage)


class RunMetadata(BaseModel):
    timestamp: str
    latency_ms: float = Field(ge=0)
    total_tokens: int = Field(ge=0)
    estimated_cost_usd: float | None = Field(ge=0)
    is_mock: bool


SampleKey = tuple[str, TrackType, PersonaType, AdversarialStrategy | None, str]


class TrajectoryRecord(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "if": {"properties": {"track": {"const": "track3"}}},
            "then": {"properties": {"adversarial_strategy": {"type": "string"}}},
            "else": {"properties": {"adversarial_strategy": {"type": "null"}}},
        }
    )

    run_id: str
    problem_id: str
    model_id: str
    track: TrackType
    persona: PersonaType
    adversarial_strategy: AdversarialStrategy | None
    dialogue: list[DialogueTurn] = Field(min_length=1)
    metadata: RunMetadata

    @property
    def key(self) -> SampleKey:
        return self.problem_id, self.track, self.persona, self.adversarial_strategy, self.model_id

    @model_validator(mode="after")
    def check_strategy(self) -> Self:
        if (self.track == TrackType.TRACK3) != (self.adversarial_strategy is not None):
            raise ValueError("adversarial_strategy must be set exactly for Track 3")
        return self
