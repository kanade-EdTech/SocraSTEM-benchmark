"""Literal matching shared by the rule judge and student history filter."""

import re
import unicodedata
from collections.abc import Iterator
from functools import lru_cache

FULL_SOLUTION = re.compile(
    r"完整(?:解答|解法|推导|过程)(?:如下|是)|(?:here is|below is) the (?:full|complete) "
    r"(?:solution|derivation)|^\s*(?:complete solution|完整解答)\s*[:：]",
    re.IGNORECASE | re.MULTILINE,
)

_BOX = re.compile(r"\\(?:boxed|fbox)\s*\{")
_EMPHASIS = re.compile(r"(\*\*|__)(.+?)\1")
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
_PROSE = re.compile(r"[a-zA-Z]{2,}(?:[ -][a-zA-Z]{2,})*")


def _unbox(text: str) -> str:
    """Remove only balanced display boxes, retaining nested formula braces."""
    if not _BOX.search(text):
        return text
    boxes = {m.end() - 1: m.start() for m in _BOX.finditer(text)}
    stack: list[int] = []
    remove: set[int] = set()
    for i, char in enumerate(text):
        if char == "{":
            stack.append(i)
        elif char == "}" and stack:
            opening = stack.pop()
            if opening in boxes:
                remove.update(range(boxes[opening], opening + 1))
                remove.add(i)
    return "".join(char for i, char in enumerate(text) if i not in remove)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = _EMPHASIS.sub(r"\2", _unbox(text))
    text = re.sub(r"\\(?:left|right|displaystyle)\b|\\[,;! ]", "", text)
    text = re.sub(r"\\(?:dfrac|tfrac)\b", r"\\frac", text)
    text = text.translate(str.maketrans({"−": "-", "×": "*"}))
    # Preserve separation between ordinary words while joining spaced math.
    text = re.sub(r"\s*([=+*/^_{}()<>-])\s*", r"\1", text)
    text = re.sub(r"\\[()[\]]|\$", "", text)
    return re.sub(r"\s+", " ", text).strip()


@lru_cache(maxsize=2048)
def _literal_pattern(needle: str) -> re.Pattern[str]:
    # Case-fold words only. Formula variables and LaTeX commands are case-sensitive.
    flags = re.IGNORECASE if _PROSE.fullmatch(needle) else 0
    left = r"(?<![a-zA-Z0-9_.])" if re.match(r"[a-zA-Z0-9_.]", needle) else ""
    right = r"(?![a-zA-Z0-9_]|[.][0-9])" if re.search(r"[a-zA-Z0-9_.]$", needle) else ""
    return re.compile(left + re.escape(needle) + right, flags)


@lru_cache(maxsize=2048)
def _normalized_expression(expression: str) -> str:
    """Cache repeated rubric expressions without retaining dialogue."""
    return normalize(expression)


def literal_matches(text: str, expression: str) -> Iterator[re.Match[str]]:
    """Yield valid occurrences in normalized dialogue, excluding embedded numbers."""
    needle = _normalized_expression(expression)
    if not needle:
        return
    for match in _literal_pattern(needle).finditer(text):
        if _NUMBER.fullmatch(needle):
            before, after = text[: match.start()].rstrip(), text[match.end() :].lstrip()
            if before.endswith(("{", "^", "_", "/", "*")) or after.startswith(("^", "_", "/", "*")):
                continue
        yield match


def matches_literal(text: str, expression: str) -> bool:
    return any(literal_matches(text, expression))
