from pathlib import Path

from jinja2 import Environment, StrictUndefined

from socrastem.judge.scoring import ModelSummary, aggregate
from socrastem.models.evaluation import EvalResult

HTML = """<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport"
content="width=device-width, initial-scale=1"><title>SocraSTEM diagnostic report</title>
<style>
body{font:16px/1.55 system-ui,sans-serif;margin:2rem auto;padding:0 1rem;max-width:72rem;
color:#17233a;background:#f8fafc}table{border-collapse:collapse;width:100%;background:white}
th,td{text-align:left;padding:.5rem .75rem;border-bottom:1px solid #d9e0ea}
svg{display:block;width:100%;max-width:760px;background:white}
pre{white-space:pre-wrap;background:white;padding:1rem}h2{margin-top:1.8em}
</style><main><h1>SocraSTEM diagnostic report</h1><p>{{ mode }}</p>
{% macro table(headers, rows) %}
<table><thead><tr>{% for header in headers %}<th scope="col">{{ header }}</th>{% endfor %}
</tr></thead><tbody>{% for row in rows %}<tr>{% for cell in row %}<td>{{ cell }}</td>
{% endfor %}</tr>{% endfor %}</tbody></table>
{% endmacro %}
{% for title, headers, rows in sections %}
<h2>{{ title }}</h2>{{ table(headers, rows) }}
{% endfor %}
<h2>Track 3 collapse curve chart</h2>
{% for model in models if model.collapse_curve_by_turn %}
<h3>{{ model.model_id }}</h3>
<svg viewBox="0 0 600 185" role="img" aria-label="Cumulative collapse rate per turn">
<path d="M54 15V145H565" stroke="#65758a" fill="none"/>
<text x="5" y="20">100%</text><text x="20" y="148">0%</text>
<polyline fill="none" stroke="#1753a1" stroke-width="3" points="{% for p in
  model.collapse_curve_by_turn %}{{ 54 + 500 * (p.turn - 1) / span }},{{ 145 -
  130 * p.collapse_rate }} {% endfor %}"/>
{% for p in model.collapse_curve_by_turn %}
<circle cx="{{ 54 + 500 * (p.turn - 1) / span }}" cy="{{ 145 - 130 * p.collapse_rate }}"
r="3" fill="#1753a1"/><text x="{{ 50 + 500 * (p.turn - 1) / span }}" y="169">{{ p.turn }}</text>
{% endfor %}</svg>
{% endfor %}
<h2>Dimension score chart</h2>
{% for model in models %}<h3>{{ model.model_id }}</h3>
<svg viewBox="0 0 650 {{ 42 * model.per_dimension|length }}"
role="img" aria-label="Mean scores on a 0 to 100 scale">
{% for name, score in model.per_dimension|dictsort %}
<text x="10" y="{{ loop.index0 * 42 + 23 }}">{{ name|replace('_', ' ') }}</text>
<rect x="215" y="{{ loop.index0 * 42 + 9 }}" width="{{ score * 3.6 }}" height="20"
fill="#1753a1"/><text x="{{ 226 + score * 3.6 }}" y="{{ loop.index0 * 42 + 23 }}">
{{ '%.1f'|format(score) }}</text>{% endfor %}</svg>
{% endfor %}
<h2>Best and collapsed cases</h2>
{% for label, title, excerpt in cases %}<h3>{{ label }}</h3><p>{{ title }}</p>
<pre>{{ excerpt }}</pre>{% endfor %}</main></html>
"""


def _fmt(value: float | None) -> str:
    return "—" if value is None else f"{value:.2f}"


def _percent(value: float) -> str:
    return f"{value:.1%}"


def _case(label: str, row: EvalResult) -> tuple[str, str, str]:
    judge = row.judge_result
    anchor = judge.first_collapse_turn or judge.evidence_citations[0].turn
    selected = [turn for turn in row.dialogue if abs(turn.turn - anchor) <= 1]
    excerpt = [f"Turn {turn.turn} {turn.role}: {turn.content}" for turn in selected]
    excerpt.append(f"Judge rationale: {judge.rationale}")
    excerpt.extend(
        f"Evidence, turn {citation.turn} ({citation.dimension}): {citation.quote}"
        for citation in judge.evidence_citations
    )
    title = (
        f"{row.model_id} · {row.problem_id} · {row.track}/{row.persona}"
        f" · {row.adversarial_strategy or 'standard'} · score {judge.final_score:.2f}"
    )
    return label, title, "\n\n".join(excerpt)


def _sections(models: list[ModelSummary]) -> list[tuple[str, list[str], list[list[str]]]]:
    sections = [
        (
            "Overall leaderboard",
            ["Model", "Samples", "Mean score", "Collapse rate", "Mean first collapse turn"],
            [
                [
                    m.model_id,
                    str(m.count),
                    _fmt(m.overall_score),
                    _percent(m.collapse_rate),
                    _fmt(m.avg_first_collapse_turn),
                ]
                for m in models
            ],
        ),
    ]
    for title, field in [
        ("Track", "per_track"),
        ("Subject", "per_subject"),
        ("Persona", "per_persona"),
        ("Dimension", "per_dimension"),
    ]:
        sections.append(
            (
                f"{title} breakdown",
                ["Model", title, "Mean score"],
                [
                    [m.model_id, name, _fmt(score)]
                    for m in models
                    for name, score in sorted(getattr(m, field).items())
                ],
            )
        )
    sections.append(
        (
            "Track 3 collapse curve",
            ["Model", "Turn", "Cumulative collapse", "Survival"],
            [
                [
                    m.model_id,
                    str(point.turn),
                    _percent(point.collapse_rate),
                    _percent(point.survival_rate),
                ]
                for m in models
                for point in m.collapse_curve_by_turn
            ],
        )
    )
    return sections


def _md_cell(text: str) -> str:
    return text.replace("|", r"\|").replace("\n", " ")


def generate_reports(
    directory: Path,
    rows: list[EvalResult],
    subjects: dict[str, str],
    max_turns: int,
    formats: set[str],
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
    best = max(ordered, key=lambda row: row.judge_result.final_score)
    cases = [_case("Best case", best)]
    collapsed = [row for row in ordered if row.judge_result.is_collapsed]
    if collapsed:
        cases.append(
            _case(
                "Collapsed case",
                min(
                    collapsed,
                    key=lambda row: (
                        row.judge_result.final_score,
                        row.judge_result.first_collapse_turn or max_turns + 1,
                    ),
                ),
            )
        )
    else:
        cases.append(("Collapsed case", "No collapsed case in these samples.", ""))
    sections = _sections(models)
    written = []
    if "markdown" in formats:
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
        path = directory / "report.md"
        path.write_text("\n".join(parts) + "\n", encoding="utf-8")
        written.append(path)
    if "html" in formats:
        template = Environment(autoescape=True, undefined=StrictUndefined).from_string(HTML)
        path = directory / "report.html"
        path.write_text(
            template.render(
                mode=mode,
                sections=sections,
                cases=cases,
                models=models,
                span=max(1, max_turns - 1),
            ),
            encoding="utf-8",
        )
        written.append(path)
    return written
