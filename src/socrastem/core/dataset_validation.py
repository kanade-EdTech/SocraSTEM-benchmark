import json
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from itertools import combinations
from pathlib import Path
from typing import Any, Literal

from jsonschema import Draft202012Validator
from pydantic import ValidationError

from socrastem.models.problem import Problem, read_problem_payloads


@dataclass(frozen=True)
class Diagnostic:
    level: Literal["error", "warning"]
    location: str
    message: str


def problem_schema() -> dict[str, Any]:
    schema = Problem.model_json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["allOf"] = [
        {
            "if": {"properties": {"solution_paths": {"maxItems": 1}}},
            "then": {
                "required": ["single_path_justification"],
                "properties": {
                    "single_path_justification": {"type": "string", "pattern": r"\S"},
                },
            },
        }
    ]
    return schema


LATEX_TOKEN = re.compile(r"\\(?:begin|end)\{([^{}]+)\}|\\[()[\]]|\$\$?")


def latex_error(text: str) -> str | None:
    stack = []
    for match in LATEX_TOKEN.finditer(text):
        preceding = text[: match.start()]
        if (len(preceding) - len(preceding.rstrip("\\"))) % 2:
            continue
        token = match[0]
        if token.startswith(r"\begin"):
            stack.append(r"\end" + "{" + match[1] + "}")
        elif token in (r"\(", r"\["):
            stack.append({r"\(": r"\)", r"\[": r"\]"}[token])
        elif token in ("$", "$$"):
            if stack and stack[-1] == token:
                stack.pop()
            else:
                stack.append(token)
        elif not stack or stack.pop() != token:
            return f"unmatched LaTeX delimiter {token}"
    return f"unclosed LaTeX delimiter, expected {stack[-1]}" if stack else None


def _strings(value: object, prefix: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(value, str):
        yield prefix, value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _strings(item, f"{prefix}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _strings(item, f"{prefix}[{index}]")


def _grams(text: str) -> set[str]:
    compact = "".join(re.findall(r"\w", text.casefold()))
    return {compact[index : index + 5] for index in range(len(compact) - 4)} or {compact}


def validate_dataset(
    path: Path,
    *,
    threshold: float = 0.85,
    fail_on_duplicates: bool = False,
    schema: dict[str, Any] | None = None,
) -> tuple[int, list[Diagnostic]]:
    if not 0 < threshold <= 1:
        raise ValueError("near-duplicate threshold must be in (0, 1]")
    validator = Draft202012Validator(schema if schema is not None else problem_schema())
    diagnostics: list[Diagnostic] = []
    identifiers: Counter[str] = Counter()
    statements = []
    count = 0
    try:
        for location, payload in read_problem_payloads(path):
            count += 1
            schema_errors = list(validator.iter_errors(payload))
            for error in schema_errors:
                diagnostics.append(
                    Diagnostic("error", f"{location} {error.json_path}", error.message)
                )
            if schema_errors:
                continue
            try:
                problem = Problem.model_validate(payload)
            except ValidationError as exc:
                diagnostics.append(Diagnostic("error", location, str(exc)))
                continue
            identifiers[problem.id] += 1
            if identifiers[problem.id] > 1:
                diagnostics.append(Diagnostic("error", location, f"duplicate id: {problem.id}"))
            statements.append((problem.id, _grams(problem.statement)))
            for field, text in _strings(payload):
                error = latex_error(text)
                if error:
                    diagnostics.append(Diagnostic("error", f"{location}{field}", error))
    except (OSError, ValueError) as exc:
        diagnostics.append(Diagnostic("error", str(path), str(exc)))
    if count == 0 and not diagnostics:
        diagnostics.append(Diagnostic("error", str(path), "empty dataset"))
    for (first, a), (second, b) in combinations(statements, 2):
        if first == second:
            continue
        similarity = len(a & b) / len(a | b)
        if similarity >= threshold:
            diagnostics.append(
                Diagnostic(
                    "error" if fail_on_duplicates else "warning",
                    f"{first}, {second}",
                    f"near-duplicate statements: Jaccard {similarity:.3f}",
                )
            )
    return count, diagnostics


def validation_json(count: int, diagnostics: list[Diagnostic]) -> str:
    return json.dumps(
        {
            "items": count,
            "errors": sum(item.level == "error" for item in diagnostics),
            "warnings": sum(item.level == "warning" for item in diagnostics),
            "diagnostics": [asdict(item) for item in diagnostics],
        },
        ensure_ascii=False,
        indent=2,
    )
