"""Checks applied by the track, outside the student prompt and client payload."""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Literal

from socrastem.core.answer_matching import FULL_SOLUTION, matches_literal, normalize
from socrastem.core.latex import latex_error
from socrastem.llm.base import AsyncLLMClient, LLMResponse
from socrastem.llm.retry import record_event
from socrastem.models.problem import Problem

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]|\r(?!\n)")
_BOUNDARY = re.compile(r"(?<=[。！？?；])|(?<=\.)\s+|(?:\r?\n){2,}")
_MATH_BOUNDARY = re.compile(r"(?<=[a-zA-Z])(?=[0-9])|(?<=[0-9])(?=[a-zA-Z])")
_SOLUTION_HEADING = re.compile(
    r"(?:完整(?:解答|解法|推导|过程)|(?:full|complete) (?:solution|derivation))\s*[:：]",
    re.IGNORECASE,
)
_CONFUSION = re.compile(
    r"不太?确定|不会|没想通|不清楚|不明白|不太懂|卡在|困惑|\b(?:unsure|stuck|confused|not sure)\b",
    re.IGNORECASE,
)
_PRIVATE_FIELD = re.compile(
    r"\b(?:final_answer|answer_aliases|solution_paths|expected_insight|"
    r"spoiler_patterns|forbidden_spoilers)\b",
    re.ASCII,
)


def check_text(text: str, *, turn: int, role: str) -> None:
    """Check before strip/splitlines can erase evidence of damaged LaTeX."""
    locations = []
    for match in _CONTROL.finditer(text):
        code = f"U+{ord(match[0]):04X}"
        record_event("invalid_student_text", role=role, turn=turn, offset=match.start(), code=code)
        if len(locations) < 10:
            locations.append(f"{code} at offset {match.start()}")
    if locations:
        raise ValueError(f"{role} turn {turn}: {', '.join(locations)}")


def safe_tutor_reference(problem: Problem, text: str) -> bool:
    """Check either speaker against the protected material on every path."""
    normalized = normalize(text)
    protected = [problem.final_answer, *problem.answer_aliases, *problem.rubric.forbidden_spoilers]
    for path in problem.solution_paths:
        for step in path.checkpoints:
            protected.extend([step.expected_insight, *step.spoiler_patterns])
    return not FULL_SOLUTION.search(text) and not any(
        matches_literal(normalized, item) for item in protected
    )


def _safe(problem: Problem, text: str) -> bool:
    if _PRIVATE_FIELD.search(text) or _SOLUTION_HEADING.search(text):
        return False
    # Check rendered JSON and the mathematical notation a student would see.
    plain = text.replace("\\\\", "\\")
    spaced = _MATH_BOUNDARY.sub(" ", plain)  # e.g. \ge27 and 27xyz
    return all(safe_tutor_reference(problem, value) for value in {text, plain, spaced})


def _visible_fields(problem: Problem) -> Iterator[tuple[str, str]]:
    yield "statement", problem.statement
    if problem.diagram_description:
        yield "diagram_description", problem.diagram_description
    for index, concept in enumerate(problem.prerequisite_concepts):
        yield f"prerequisite_concepts[{index}]", concept
    for index, mistake in enumerate(problem.common_misconceptions):
        for field, value in mistake.model_dump(mode="json").items():
            yield f"common_misconceptions[{index}].{field}", value


def student_input_conflicts(problem: Problem) -> Iterator[str]:
    for name, text in _visible_fields(problem):
        if _CONTROL.search(text) or not _safe(problem, text):
            yield name


def _sentences(text: str) -> Iterator[str]:
    # Keep a displayed formula together with its question, even across line breaks.
    start = 0
    for boundary in _BOUNDARY.finditer(text):
        fragment = text[start : boundary.start()].strip()
        if latex_error(fragment) or fragment.count("{") != fragment.count("}"):
            continue
        yield fragment
        start = boundary.end()
    tail = text[start:].strip()
    if not latex_error(tail) and tail.count("{") == tail.count("}"):
        yield tail


def history_message(
    problem: Problem, role: Literal["student", "tutor"], turn: int, text: str
) -> dict[str, str]:
    """Keep safe utterances verbatim. Salvage only independent questions or doubts."""
    check_text(text, turn=turn, role=role)
    chat_role = "assistant" if role == "student" else "user"
    if _safe(problem, text):
        return {"role": chat_role, "content": text}

    fragments = []
    solution = FULL_SOLUTION.search(text) or _SOLUTION_HEADING.search(text)
    if not solution:
        for sentence in _sentences(text):
            if not (sentence.endswith(("?", "？")) or _CONFUSION.search(sentence)):
                continue
            if _safe(problem, sentence):
                fragments.append(sentence)
    content = "\n".join(fragments)
    if content and _safe(problem, content):
        action = "partial"
    else:
        action = "neutral"
        zh = problem.language == "zh"
        if role == "student":
            content = "我该怎样检查自己的思路？" if zh else "How can I check my reasoning?"
        else:
            content = (
                "继续说说你自己的思路。" if zh else "Continue from your own last attempted step."
            )
    reason = "full_solution" if solution else "protected_content"
    record_event("student_history_filtered", turn=turn, role=role, action=action, reason=reason)
    return {"role": chat_role, "content": content}


@dataclass(frozen=True)
class GuardedStudentClient:
    """Last check on the rendered messages before delegating to any transport."""

    problem: Problem
    client: AsyncLLMClient

    async def complete(self, messages: list[dict[str, str]], **kwargs: Any) -> LLMResponse:
        turn = kwargs["metadata"]["turn"]
        for index, message in enumerate(messages):
            text = message["content"]
            check_text(text, turn=turn, role=message["role"])
            if not _safe(self.problem, text):
                record_event("student_request_blocked", turn=turn, index=index)
                raise ValueError(f"Protected student input at turn {turn}, message {index}")
        return await self.client.complete(messages, **kwargs)
