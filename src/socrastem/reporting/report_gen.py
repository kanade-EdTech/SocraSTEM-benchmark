from pathlib import Path

from jinja2 import Environment, PackageLoader, StrictUndefined

from socrastem.judge.scoring import aggregate
from socrastem.models.evaluation import EvalResult
from socrastem.reporting.content import audit_sections, build_sections, select_cases
from socrastem.reporting.markdown import render_markdown


def generate_reports(
    directory: Path,
    rows: list[EvalResult],
    subjects: dict[str, str],
    max_turns: int,
    formats: set[str],
    *,
    ledger_directory: Path | None = None,
) -> list[Path]:
    if not rows:
        raise ValueError("no judged trajectories to report")
    ordered = sorted(rows, key=lambda row: tuple(str(item) for item in row.key))
    models = aggregate(ordered, subjects, max_turns)
    mode = (
        "Mock smoke-test results"
        if all(row.metadata.is_mock for row in rows)
        else ("Live evaluation results")
    )
    cases = select_cases(ordered, max_turns)
    sections = build_sections(models)
    sections.extend(audit_sections(ledger_directory or directory, ordered))
    written = []
    if "markdown" in formats:
        path = directory / "report.md"
        path.write_text(render_markdown(mode, sections, cases), encoding="utf-8")
        written.append(path)
    if "html" in formats:
        template = Environment(
            loader=PackageLoader("socrastem", "reporting/templates"),
            autoescape=True,
            undefined=StrictUndefined,
        ).get_template("report.html.j2")
        path = directory / "report.html"
        rendered = template.render(
            mode=mode,
            sections=sections,
            cases=cases,
            models=models,
            span=max(1, max_turns - 1),
        )
        # Keep URLs quoted by a model as visible text without literal URL schemes.
        path.write_text(
            rendered.replace("https://", "https&#58;//").replace("http://", "http&#58;//"),
            encoding="utf-8",
        )
        written.append(path)
    return written
