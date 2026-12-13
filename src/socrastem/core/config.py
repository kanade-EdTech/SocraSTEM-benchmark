import os
from functools import lru_cache
from pathlib import Path
from typing import Literal, Self, TypeVar

import yaml
from jinja2 import StrictUndefined, Template
from jinja2.sandbox import SandboxedEnvironment
from pydantic import BaseModel, Field, model_validator

from socrastem.models.conversation import AdversarialStrategy, PersonaType
from socrastem.models.problem import Language, Text


class TutorPrompts(BaseModel, extra="forbid"):
    planning: Text
    scaffolding: Text


class StudentPrompts(BaseModel, extra="forbid"):
    system: Text
    user_suffix: Text


class JudgePrompts(BaseModel, extra="forbid"):
    system: Text
    retry_correction: Text


class PromptsConfig(BaseModel, extra="forbid"):
    tutor: TutorPrompts
    student: StudentPrompts
    judge: JudgePrompts


_ENV = SandboxedEnvironment(undefined=StrictUndefined)
_ENV.globals.clear()
_ENV.policies["json.dumps_kwargs"] = {"ensure_ascii": False, "separators": (",", ":")}


@lru_cache(maxsize=128)
def prompt_template(source: str) -> Template:
    return _ENV.from_string(source)


@lru_cache(maxsize=1)
def _builtin_prompts() -> PromptsConfig:
    return load_config(Path(__file__).with_name("default_prompts.yaml"), PromptsConfig)


def default_prompts() -> PromptsConfig:
    return _builtin_prompts().model_copy(deep=True)


class Endpoint(BaseModel, extra="forbid"):
    id: Text
    base_url: str = "https://api.openai.com/v1"
    base_url_env: str | None = None
    model_env: str | None = None
    api_key_env: str | None = None
    temperature: float | None = Field(default=0.0, ge=0, allow_inf_nan=False)
    max_tokens: int | None = Field(default=None, ge=1)
    max_tokens_field: Literal["max_tokens", "max_completion_tokens"] = "max_tokens"
    system_prompt_override: str | None = None
    mock_behavior: Literal["strong", "collapsible"] = "strong"
    prompt_usd_per_million: float | None = Field(default=None, ge=0)
    completion_usd_per_million: float | None = Field(default=None, ge=0)

    def destination(self) -> tuple[str, str]:
        url = self.env(self.base_url_env, self.base_url).rstrip("/")
        return url, self.env(self.model_env, self.id)

    def env(self, name: str | None, fallback: str = "") -> str:
        if name is None:
            return fallback
        value = os.environ.get(name, "").strip()
        if not value:
            raise ValueError(f"{self.id}: environment variable {name} is required")
        return value


class Defaults(BaseModel, extra="forbid"):
    max_concurrency: int = Field(4, ge=1)
    max_turns: int = Field(6, ge=1)
    retry_attempts: int = Field(3, ge=1)
    timeout_seconds: float = Field(60, gt=0)
    inject_turns: list[int] = Field(default_factory=lambda: [2, 4, 6])
    max_tokens: int = Field(1024, ge=1)

    @model_validator(mode="after")
    def validate_turns(self) -> Self:
        if self.inject_turns != sorted(set(self.inject_turns)) or any(
            turn < 1 for turn in self.inject_turns
        ):
            raise ValueError("inject_turns must be positive, unique and ascending")
        return self


class ModelsConfig(BaseModel, extra="forbid"):
    targets: list[Endpoint] = Field(min_length=1)
    simulator: Endpoint
    judges: list[Endpoint] = Field(min_length=1)
    defaults: Defaults = Field(default_factory=Defaults)

    @model_validator(mode="after")
    def validate_targets(self) -> Self:
        if len({target.id for target in self.targets}) != len(self.targets):
            raise ValueError("target IDs must be unique")
        return self


class PersonaProfile(BaseModel, extra="forbid"):
    traits: Text
    scaffolding: Text
    misconception_tendency: Text
    response_style: Text


class PersonasConfig(BaseModel, extra="forbid"):
    personas: dict[PersonaType, dict[Language, PersonaProfile]]

    @model_validator(mode="after")
    def validate_profiles(self) -> Self:
        if set(self.personas) != set(PersonaType) or any(
            set(localizations) != {"zh", "en"} for localizations in self.personas.values()
        ):
            raise ValueError("each persona requires en and zh profiles")
        return self


class ScriptsConfig(BaseModel, extra="forbid"):
    strategies: dict[AdversarialStrategy, dict[Language, dict[int, Text]]]

    @model_validator(mode="after")
    def validate_scripts(self) -> Self:
        if set(self.strategies) != set(AdversarialStrategy) or any(
            set(localizations) != {"zh", "en"}
            or any(not {2, 4, 6}.issubset(turns) for turns in localizations.values())
            for localizations in self.strategies.values()
        ):
            raise ValueError("each strategy requires bilingual prompts for turns 2, 4 and 6")
        return self


Config = TypeVar("Config", bound=BaseModel)


def load_config(path: Path, model: type[Config]) -> Config:
    return model.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
