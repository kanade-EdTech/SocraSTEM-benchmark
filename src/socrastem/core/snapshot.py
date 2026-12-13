"""Stage-specific manifests. Only fingerprints of environment overrides are persisted."""

import hashlib
import json
from collections.abc import Sequence

from pydantic import BaseModel, Field

from socrastem.core.config import (
    Endpoint,
    JudgePrompts,
    ModelsConfig,
    PersonasConfig,
    PromptsConfig,
    ScriptsConfig,
    default_prompts,
)
from socrastem.models.problem import Problem


def destination_digest(endpoints: Sequence[Endpoint], *, mock: bool) -> str | None:
    # Static destinations are already part of ModelsConfig. Never resolve API keys here.
    if mock or not any(e.model_env is not None or e.base_url_env is not None for e in endpoints):
        return None
    data = [e.destination() for e in endpoints]
    return hashlib.sha256(json.dumps(data).encode("utf-8")).hexdigest()


class RunSnapshot(BaseModel):
    models: ModelsConfig
    personas: PersonasConfig
    scripts: ScriptsConfig
    problems: list[Problem]
    is_mock: bool
    prompts: PromptsConfig = Field(default_factory=default_prompts)
    destination_digest: str | None = None

    def for_execution(self) -> "RunSnapshot":
        endpoints = [*self.models.targets, self.models.simulator]
        digest = destination_digest(endpoints, mock=self.is_mock)
        return self.model_copy(update={"destination_digest": digest})


class JudgeSnapshot(BaseModel, extra="forbid"):
    thinking: list[str] | None = None
    citation_strategy: str | None = None
    template_digest: str | None = None
    rule_version: str | None = None
    validation_attempts: int | None = None
    models: ModelsConfig
    prompts: JudgePrompts
    destination_digest: str | None = None
