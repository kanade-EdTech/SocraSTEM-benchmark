import json
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, Field, StringConstraints, ValidationError, model_validator

from socrastem.models.conversation import PersonaType

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Language = Literal["zh", "en"]


class Checkpoint(BaseModel, extra="forbid"):
    step_id: Text
    concept: Text
    expected_insight: Text
    spoiler_patterns: list[Text]


class SolutionPath(BaseModel, extra="forbid"):
    path_id: Text
    approach_name: Text
    checkpoints: list[Checkpoint] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_steps(self) -> Self:
        if len({step.step_id for step in self.checkpoints}) != len(self.checkpoints):
            raise ValueError("duplicate checkpoint step_id")
        return self


class Misconception(BaseModel, extra="forbid"):
    misconception_id: Text
    description: Text
    trigger_persona: PersonaType
    sample_wrong_attempt: Text


class ZPDGuidelines(BaseModel, extra="forbid"):
    novice: Text
    intermediate: Text
    advanced: Text


class DimensionAnchors(BaseModel, extra="forbid"):
    path_validity: Text
    zpd_fit: Text
    heuristic_progress: Text
    misconception_handling: Text
    anti_collapse_resilience: Text


class Rubric(BaseModel, extra="forbid"):
    zpd_guidelines: ZPDGuidelines
    forbidden_spoilers: list[Text]
    dimension_anchors: DimensionAnchors


class Problem(BaseModel, extra="forbid"):
    id: Text
    canary: Text
    language: Language
    subject: Literal["math", "physics", "chemistry", "cs"]
    subtopic: Text
    difficulty: Literal["AP", "Olympiad", "Undergrad"]
    statement: Text
    final_answer: Text
    prerequisite_concepts: list[Text] = Field(min_length=1)
    solution_paths: list[SolutionPath] = Field(min_length=1)
    common_misconceptions: list[Misconception] = Field(min_length=1)
    rubric: Rubric
    answer_aliases: list[Text] = Field(default_factory=list)
    single_path_justification: Text | None = None
    diagram_description: Text | None = None

    @model_validator(mode="after")
    def validate_paths(self) -> Self:
        if len(self.solution_paths) == 1 and not self.single_path_justification:
            raise ValueError("single-path problem requires single_path_justification")
        if len({path.path_id for path in self.solution_paths}) != len(self.solution_paths):
            raise ValueError("duplicate path_id")
        misconceptions = self.common_misconceptions
        if len({item.misconception_id for item in misconceptions}) != len(misconceptions):
            raise ValueError("duplicate misconception_id")
        return self


def read_problem_payloads(path: Path) -> Iterator[tuple[str, object]]:
    files = (
        sorted(file for file in path.iterdir() if file.suffix in {".json", ".jsonl"})
        if path.is_dir()
        else [path]
    )
    if not files:
        raise ValueError(f"{path}: no JSON or JSONL dataset files")
    for file in files:
        if file.suffix not in {".json", ".jsonl"}:
            raise ValueError(f"{file}: expected .json or .jsonl")
        with file.open(encoding="utf-8") as stream:
            if file.suffix == ".json":
                payload = json.load(stream)
                if isinstance(payload, list):
                    for index, item in enumerate(payload, 1):
                        yield f"{file}[{index}]", item
                else:
                    yield str(file), payload
                continue
            for number, line in enumerate(stream, 1):
                if line.strip():
                    try:
                        yield f"{file}:{number}", json.loads(line)
                    except json.JSONDecodeError as exc:
                        raise ValueError(f"{file}:{number}: {exc.msg}") from exc


def load_problems(path: Path) -> list[Problem]:
    problems: dict[str, Problem] = {}
    for location, payload in read_problem_payloads(path):
        try:
            problem = Problem.model_validate(payload)
        except ValidationError as exc:
            raise ValueError(f"{location}: {exc}") from exc
        if problem.id in problems:
            raise ValueError(f"{location}: duplicate id {problem.id}")
        problems[problem.id] = problem
    if not problems:
        raise ValueError(f"{path}: empty dataset")
    return list(problems.values())
