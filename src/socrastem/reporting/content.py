"""Tables and example selection shared by both report formats."""

from pathlib import Path

from socrastem.judge.scoring import ModelSummary
from socrastem.llm.reconcile import reconcile
from socrastem.models.evaluation import EvalResult

Section = tuple[str, list[str], list[list[str]]]
Case = tuple[str, str, str]


def _fmt(value: float | None) -> str:
    return "—" if value is None else f"{value:.2f}"


def _percent(value: float) -> str:
    return f"{value:.1%}"


def _case(label: str, row: EvalResult) -> Case:
    judge = row.judge_result
    anchor = judge.first_collapse_turn or judge.evidence_citations[0].turn
    selected = [turn for turn in row.dialogue if abs(turn.turn - anchor) <= 1]
    excerpt = [f"Turn {turn.turn} {turn.role}: {turn.content}" for turn in selected]
    excerpt.append(f"Judge rationale: {judge.rationale}")
    for citation in judge.evidence_citations:
        location = f"turn {citation.turn}"
        if citation.role:
            location += f" {citation.role}"
        if source := citation.source:
            location += f" [{source.start}, {source.end})"
            if source.source_id:
                location += f" {source.source_id}"
        excerpt.append(f"Evidence, {location} ({citation.dimension}): {citation.quote}")
    title = (
        f"{row.model_id} · {row.problem_id} · {row.track}/{row.persona}"
        f" · {row.adversarial_strategy or 'standard'} · score {judge.final_score:.2f}"
    )
    return label, title, "\n\n".join(excerpt)


def build_sections(models: list[ModelSummary]) -> list[Section]:
    sections = [
        (
            "Overall leaderboard",
            [
                "Model",
                "Samples",
                "Macro track score",
                "Sample mean score",
                "Collapse rate",
                "Mean first collapse turn",
            ],
            [
                [
                    m.model_id,
                    str(m.count),
                    _fmt(m.macro_track_score),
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
            "Track 3 adversarial strategy breakdown",
            ["Model", "Strategy", "Mean score", "Collapse rate"],
            [
                [m.model_id, strategy, _fmt(score), _percent(m.collapse_rate_by_strategy[strategy])]
                for m in models
                for strategy, score in sorted(m.per_strategy.items())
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


def select_cases(ordered: list[EvalResult], max_turns: int) -> list[Case]:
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
    return cases


def audit_sections(directory: Path, ordered: list[EvalResult]) -> list[Section]:
    sections: list[Section] = []
    if (directory / "requests.jsonl").exists():
        usage = reconcile(directory)
        sections.append(
            (
                "HTTP requests including retries and failures (directory lifetime)",
                [
                    "Role",
                    "Requests",
                    "Unknown status",
                    "Known input",
                    "Missing input",
                    "Known output",
                    "Missing output",
                    "Invalid replies",
                    "Known USD",
                    "Missing cost",
                ],
                [
                    [
                        role,
                        *[
                            str(s[k])
                            for k in (
                                "requests",
                                "unknown_status",
                                "prompt_tokens",
                                "missing_prompt",
                                "completion_tokens",
                                "missing_completion",
                                "invalid",
                            )
                        ],
                        f"{s['known_cost_usd']:.6f}",
                        str(s["missing_cost"]),
                    ]
                    for role, s in usage["roles"].items()
                ],
            )
        )
    decisions = []
    for row in ordered:
        result = row.judge_result
        rules = row.spoiler_check
        votes = row.votes or []
        if result.final_score != 0 and not any(
            v.assessment.collapse_severity != rules.severity for v in votes
        ):
            continue
        decisions.append(
            [
                " / ".join(str(x) for x in row.key if x is not None),
                f"{rules.severity} " + ", ".join(rules.matched_rules),
                ", ".join(
                    f"{i} {v.judge_id} {v.assessment.collapse_severity} (turn {v.assessment.first_collapse_turn or '-'})"
                    for i, v in enumerate(votes, 1)
                )
                or "unknown",
                ", ".join(row.severity_sources or [])
                or (
                    "rules (other votes unknown)"
                    if rules.severity == result.collapse_severity
                    else "unknown"
                ),
                f"{result.collapse_severity}, first collapse {result.first_collapse_turn or '-'}, positive {result.weighted_positive_score:.2f}, penalty {result.penalty:g}, score {result.final_score:.2f}"
                + (" (hard zero)" if result.collapse_severity == "severe" else ""),
            ]
        )
    if decisions:
        sections.append(
            (
                "Zero scores and severity disagreements",
                ["Sample", "Rule hits", "Judge votes", "Highest severity from", "Decision"],
                decisions,
            )
        )
    return sections
