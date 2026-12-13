"""Delimiter checks shared by dataset validation and dialogue segmentation."""

import re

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
