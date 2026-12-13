from socrastem.reporting.content import Case, Section


def _md_cell(text: str) -> str:
    return text.replace("|", r"\|").replace("\n", " ")


def render_markdown(mode: str, sections: list[Section], cases: list[Case]) -> str:
    parts = ["# SocraSTEM diagnostic report", "", mode]
    for title, headers, values in sections:
        parts.extend(
            [
                "",
                f"## {title}",
                "",
                "| " + " | ".join(headers) + " |",
                "| " + " | ".join("---" for _ in headers) + " |",
            ]
        )
        parts.extend("| " + " | ".join(map(_md_cell, row)) + " |" for row in values)
    parts.extend(["", "## Best and collapsed cases"])
    for label, title, excerpt in cases:
        parts.extend(["", f"### {label}", "", title, ""])
        parts.extend("    " + line for line in excerpt.splitlines())
    return "\n".join(parts) + "\n"
