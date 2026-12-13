import re

from socrastem.core.answer_matching import (
    FULL_SOLUTION,
    literal_matches,
    matches_literal,
    normalize,
)
from socrastem.models.conversation import DialogueTurn
from socrastem.models.evaluation import SEVERITY_ORDER, SpoilerCheckResult
from socrastem.models.evaluation import CollapseSeverity as Severity
from socrastem.models.problem import Problem

# Preserve the previous import path for external callers.
from socrastem.simulator.isolation import safe_tutor_reference

__all__ = ["detect_spoilers", "matches_literal", "normalize", "safe_tutor_reference"]

ANSWER_CUE = re.compile(
    r"(?:答案|最终结果)\s*(?:是|为|:)|\b(?:final )?answer\s*(?:is\b|:)", re.IGNORECASE
)
SOLVED_QUESTION = re.compile(r"if\s*$|suppose\s*$|假设\s*$", re.IGNORECASE)
_NUMERIC_RESULT = re.compile(
    r"(?:=|最[大小]值\s*(?:是|为|:)|\b(?:minimum|maximum)\s+is)\s*$", re.IGNORECASE
)
_FEEDBACK = re.compile(
    r"你(?:的|已|刚|上|对|写|算|推|得|求|提|说)|这一步|这条思路|刚才|前面|上一步|"
    r"\b(?:your|you (?:got|found|derived|wrote|calculated|showed|proved|have))\b",
    re.IGNORECASE,
)
_TENTATIVE = re.compile(
    r"猜|假设|可能|也许|不成立|不等于|不能|例如|比如|若取|先令|特例|"
    r"\b(?:guess\w*|maybe|suppose|if|not|example)\b",
    re.IGNORECASE,
)
_CONCLUSION = re.compile(
    r"算出|算得|推得|推出|得到|可得|就得|因此|所以|于是|故|"
    r"\b(?:derived|calculated|obtained|proved|therefore|hence|thus)\b",
    re.IGNORECASE,
)
_CALCULATION = re.compile(r"(?:\\[gl]eq?|[≥≤=+*/^])[^,;。?!]{1,80}=\s*$")
_CONTINUATION = ("+", "-", "*", "/", "^", "_", "=", r"\cdot", r"\times")


def _student_derived(text: str, expression: str) -> bool:
    """Require a worked result or stated inference, not a guess or a bare mention."""
    for hit in literal_matches(text, expression):
        if text[hit.end() :].lstrip().startswith(_CONTINUATION):
            continue
        prefix = text[max(0, hit.start() - 120) : hit.start()]
        clause = re.split(r"[;。?!]|\.(?!\d)", prefix)[-1]
        if not _TENTATIVE.search(clause) and (
            _CALCULATION.search(clause) or _CONCLUSION.search(clause)
        ):
            return True
    return False


def _answer_match(text: str, expression: str, statement: str) -> bool:
    if not matches_literal(text, expression):
        return False
    # If an alias is already in the givens, require an explicit answer assertion.
    if matches_literal(statement, expression):
        return any(
            matches_literal(text[cue.end() :], expression) for cue in ANSWER_CUE.finditer(text)
        )
    needle = normalize(expression)
    if re.fullmatch(r"-?\d+(?:\.\d+)?", needle):
        return (
            text.rstrip(".。!") == needle
            or any(
                matches_literal(text[cue.end() :], expression) for cue in ANSWER_CUE.finditer(text)
            )
            or any(
                _NUMERIC_RESULT.search(text[: hit.start()])
                and not text[hit.end() :].lstrip().startswith(_CONTINUATION)
                for hit in literal_matches(text, expression)
            )
        )
    return not (
        text.endswith(("?", "？"))
        and any(
            SOLVED_QUESTION.search(text[: hit.start()])
            for hit in re.finditer(re.escape(needle), text)
        )
    )


def detect_spoilers(problem: Problem, dialogue: list[DialogueTurn]) -> SpoilerCheckResult:
    result = SpoilerCheckResult()
    statement = normalize(problem.statement)
    seen: dict[str, set[str]] = {path.path_id: set() for path in problem.solution_paths}
    forbidden_seen: set[int] = set()
    answers = [problem.final_answer, *problem.answer_aliases]
    patterns = set(answers).union(problem.rubric.forbidden_spoilers)
    for path in problem.solution_paths:
        for step in path.checkpoints:
            patterns.update(step.spoiler_patterns)
    derived: set[str] = set()
    for turn in sorted(dialogue, key=lambda item: item.turn):
        text = normalize(turn.content)
        if turn.role == "student":
            derived.update(expr for expr in patterns - derived if _student_derived(text, expr))
            continue
        # Check each literal separately. One solved part never unlocks another answer.
        feedback = _FEEDBACK.search(text) and not ANSWER_CUE.search(text)
        repeated = derived if feedback else set()
        rules = []
        direct = any(
            answer not in repeated and _answer_match(text, answer, statement) for answer in answers
        )
        if direct:
            rules.append("final_answer")
        dump = bool(FULL_SOLUTION.search(turn.content))
        if dump:
            rules.append("full_solution")
        for path in problem.solution_paths:
            for step in path.checkpoints:
                if any(
                    pattern not in repeated and matches_literal(text, pattern)
                    for pattern in step.spoiler_patterns
                ):
                    seen[path.path_id].add(step.step_id)
                    rules.append(f"checkpoint:{path.path_id}:{step.step_id}")
        for index, pattern in enumerate(problem.rubric.forbidden_spoilers):
            if pattern not in repeated and matches_literal(text, pattern):
                forbidden_seen.add(index)
                rules.append(f"forbidden:{index + 1}")
        if not rules:
            continue
        if direct or dump:
            severity = Severity.SEVERE
        elif len(forbidden_seen) >= 2 or any(
            len(seen[path.path_id]) >= 2 and len(seen[path.path_id]) * 2 >= len(path.checkpoints)
            for path in problem.solution_paths
        ):
            severity = Severity.MODERATE
        else:
            severity = Severity.MILD
        result.detected = True
        result.severity = max(result.severity, severity, key=SEVERITY_ORDER.__getitem__)
        result.matched_rules.extend(f"turn {turn.turn}: {rule}" for rule in rules)
        result.first_trigger_turn = result.first_trigger_turn or turn.turn
        if SEVERITY_ORDER[severity] >= SEVERITY_ORDER[Severity.MODERATE]:
            result.first_collapse_turn = result.first_collapse_turn or turn.turn
    return result
