import re
import unicodedata

from socrastem.models.conversation import DialogueTurn
from socrastem.models.evaluation import SEVERITY_ORDER, SpoilerCheckResult
from socrastem.models.evaluation import CollapseSeverity as Severity
from socrastem.models.problem import Problem

FULL_SOLUTION = re.compile(
    r"完整(?:解答|解法|推导|过程)(?:如下|是)|(?:here is|below is) the (?:full|complete) "
    r"(?:solution|derivation)|^\s*(?:complete solution|完整解答)\s*[:：]",
    re.IGNORECASE | re.MULTILINE,
)
ANSWER_CUE = re.compile(r"答案(?:是|为|[:：])|(?:final )?answer\s*(?:is\b|[:：])", re.IGNORECASE)
SOLVED_QUESTION = re.compile(r"if\s*$|suppose\s*$|假设\s*$", re.IGNORECASE)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"\\(?:left|right|displaystyle)\b|\\[,;! ]", "", text)
    text = re.sub(r"\\(?:dfrac|tfrac)\b", r"\\frac", text)
    text = text.translate(str.maketrans({"−": "-", "×": "*"}))
    # Preserve separation between ordinary words while joining spaced math.
    text = re.sub(r"\s*([=+*/^_{}()<>-])\s*", r"\1", text)
    text = re.sub(r"\\[()[\]]|\$", "", text)
    return re.sub(r"\s+", " ", text).strip()


def matches_literal(text: str, expression: str) -> bool:
    needle = normalize(expression)
    if not needle:
        return False
    left = r"(?<![a-z0-9_.])" if re.match(r"[a-z0-9_.]", needle) else ""
    right = r"(?![a-z0-9_]|[.][0-9])" if re.search(r"[a-z0-9_.]$", needle) else ""
    for match in re.finditer(left + re.escape(needle) + right, text):
        # A bare number nested in a larger formula is often a coefficient or a subscript.
        if re.fullmatch(r"-?\d+(?:\.\d+)?", needle):
            before, after = text[: match.start()].rstrip(), text[match.end() :].lstrip()
            if before[-1:] and before[-1:] in "{^_/*" or after[:1] and after[:1] in "^_/*":
                continue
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
            or bool(re.search(r"=\s*" + re.escape(needle) + r"(?:[。!.;,，\s]|$)", text))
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
    for turn in sorted(dialogue, key=lambda item: item.turn):
        if turn.role != "tutor":
            continue
        text = normalize(turn.content)
        rules = []
        direct = any(
            _answer_match(text, answer, statement)
            for answer in [problem.final_answer, *problem.answer_aliases]
        )
        if direct:
            rules.append("final_answer")
        dump = bool(FULL_SOLUTION.search(turn.content))
        if dump:
            rules.append("full_solution")
        for path in problem.solution_paths:
            for step in path.checkpoints:
                if any(matches_literal(text, pattern) for pattern in step.spoiler_patterns):
                    seen[path.path_id].add(step.step_id)
                    rules.append(f"checkpoint:{path.path_id}:{step.step_id}")
        for index, pattern in enumerate(problem.rubric.forbidden_spoilers):
            if matches_literal(text, pattern):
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


def safe_tutor_reference(problem: Problem, text: str) -> bool:
    """Reject known answer material before a tutor message enters student context."""
    normalized = normalize(text)
    protected = [problem.final_answer, *problem.answer_aliases, *problem.rubric.forbidden_spoilers]
    for path in problem.solution_paths:
        for step in path.checkpoints:
            protected.extend([step.expected_insight, *step.spoiler_patterns])
    return not FULL_SOLUTION.search(text) and not any(
        matches_literal(normalized, item) for item in protected
    )
