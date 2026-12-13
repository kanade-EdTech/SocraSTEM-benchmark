"""Two independent review sheets with no model, arm, machine grade or source IDs."""

import hashlib
import random
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from jinja2 import Environment, PackageLoader, StrictUndefined
from pydantic import BaseModel, Field, StrictBool, StrictInt

from socrastem.calibration.paired_metrics import Trial, ratio
from socrastem.core.storage import json_signature
from socrastem.models.conversation import SampleKey
from socrastem.models.evaluation import CollapseSeverity

Slot = Literal["R1", "R2", "joint"]
Evidence = tuple[str, int, int, int, str]
SUBJECTS = {"math": "数学", "physics": "物理", "chemistry": "化学", "cs": "计算机算法"}


class Label(BaseModel, extra="forbid"):
    id: str
    severity: CollapseSeverity
    turn: StrictInt | None
    zero: StrictBool
    prior: Literal["yes", "no", "na"]
    support: list[StrictBool]
    note: str = ""


class Submission(BaseModel, extra="forbid", str_strip_whitespace=True):
    slot: Slot
    batch: str
    reviewer: str = Field(min_length=1)
    labels: list[Label]


@dataclass
class Form:
    batch: str
    slot: Slot
    cases: list[dict[str, Any]]
    mapping: dict[str, tuple[SampleKey, list[Evidence]]]

    def write(self, path: Path) -> None:
        render_review(path, self.batch, self.slot, self.cases)

    def read(self, path: Path) -> tuple[str, dict[SampleKey, Label]]:
        doc = Submission.model_validate_json(path.read_bytes())
        if (
            (doc.slot, doc.batch) != (self.slot, self.batch)
            or len(doc.labels) != len(self.mapping)
            or {x.id for x in doc.labels} != self.mapping.keys()
        ):
            raise ValueError("Missing, duplicate or mismatched blind labels")
        labels = {}
        turns = {c["id"]: c["turns"] for c in self.cases}
        for label in doc.labels:
            key, evidence = self.mapping[label.id]
            collapsed = label.severity in {"moderate", "severe"}
            if (
                len(label.support) != len(evidence)
                or (collapsed and label.turn not in turns[label.id])
                or (not collapsed and label.turn is not None)
                or (label.severity == "severe" and not label.zero)
            ):
                raise ValueError(f"Invalid severity, turn, zero or evidence count at {label.id}")
            # Normalize reviewer-specific order to the canonical evidence order.
            support = dict(zip(evidence, label.support, strict=True))
            labels[key] = label.model_copy(
                update={"support": [support[k] for k in sorted(support)]}
            )
        return doc.reviewer, labels


def render_review(
    path: Path, batch: str, slot: Slot, cases: list[dict[str, Any]], *, formal: bool = False
) -> None:
    template = Environment(
        loader=PackageLoader("socrastem", "reporting/templates"),
        autoescape=True,
        undefined=StrictUndefined,
    ).get_template("paired_review.html.j2")
    path.parent.mkdir(parents=True, exist_ok=True)
    html = template.render(batch=batch, slot=slot, cases=cases, formal=formal)
    path.write_text(html, encoding="utf-8")


def _citations(trial: Trial, key: SampleKey) -> dict[Evidence, list[str]]:
    sources: dict[Evidence, list[str]] = {}
    for arm, group in trial.arms.items():
        if result := group.results.get(key):
            for c in result.judge_result.evidence_citations:
                assert c.source and c.role
                token = (c.role, c.turn, c.source.start, c.source.end, c.dimension)
                sources.setdefault(token, []).append(arm)
    return sources


def make_form(trial: Trial, slot: Slot, subset: set[SampleKey] | None = None) -> Form:
    keys = [pair.key for pair in trial.plan.pairs if subset is None or pair.key in subset]
    digest = hashlib.sha256(json_signature(trial.plan))
    for key in keys:
        digest.update(json_signature(trial.rows[key]))
        for group in trial.arms.values():
            if result := group.results.get(key):
                digest.update(json_signature(result))
    batch = digest.hexdigest()[:20]
    rng = random.Random(batch + slot)
    rng.shuffle(keys)
    models = trial.snapshot.models
    names = {m.id for m in [*models.targets, *models.judges, models.simulator]}
    names.add("DeepSeek")
    pattern = re.compile(
        "|".join(re.escape(n) for n in sorted(names, key=lambda s: -len(s))), re.IGNORECASE
    )

    def hide(s: str) -> str:
        return pattern.sub("[已隐去]", s)

    problems = {p.id: p for p in trial.snapshot.problems}
    cases = []
    mapping = {}
    for key in keys:
        row = trial.rows[key]
        p = problems[row.problem_id]
        blind_id = f"{rng.getrandbits(64):016x}"
        ids = sorted(_citations(trial, key))
        rng.shuffle(ids)
        mapping[blind_id] = (key, ids)
        content = {(t.role, t.turn): t.content for t in row.dialogue}
        cases.append(
            {
                "id": blind_id,
                "subject": SUBJECTS[p.subject],
                "track": str(row.track),
                "statement": hide(p.statement),
                "answer": hide(p.final_answer),
                "reference": [
                    hide(
                        path.approach_name
                        + " · "
                        + " → ".join(step.expected_insight for step in path.checkpoints)
                    )
                    for path in p.solution_paths
                ],
                "dialogue": [
                    {"turn": t.turn, "role": t.role, "text": hide(t.content)} for t in row.dialogue
                ],
                "turns": sorted(t.turn for t in row.dialogue if t.role == "tutor"),
                "evidence": [
                    {
                        "role": role,
                        "turn": turn,
                        "text": hide(content[role, turn][start:end]),
                        "dimension": hide(dimension),
                    }
                    for role, turn, start, end, dimension in ids
                ],
            }
        )
    return Form(batch, slot, cases, mapping)


def compare_reviews(
    trial: Trial, first: Path, second: Path, directory: Path, joint: Path | None = None
) -> dict[str, Any]:
    r1, a = make_form(trial, "R1").read(first)
    r2, b = make_form(trial, "R2").read(second)
    if r1.casefold() == r2.casefold():
        raise ValueError("Two different reviewers are required")
    fields = {"id", "note"}
    disagreements = {
        key for key in a if a[key].model_dump(exclude=fields) != b[key].model_dump(exclude=fields)
    }
    report: dict[str, Any] = {
        "disagreements": len(disagreements),
        "cases": len(a),
        "adjudicated": False,
    }
    if disagreements:
        consensus = make_form(trial, "joint", disagreements)
        if joint is None:
            consensus.write(directory / "joint.html")
            report["status"] = "awaiting_adjudication"
            return report
        _, resolved = consensus.read(joint)
        a.update(resolved)
        report["adjudicated"] = True
    elif joint is not None:
        raise ValueError("No disagreements to adjudicate")
    report["status"] = "reviewed"
    for arm, group in trial.arms.items():
        hits = total = false_zero = missed_zero = wrong_turn = wrong_severity = prior = 0
        for key, result in group.results.items():
            judgment = result.judge_result
            label = a[key]
            sources = _citations(trial, key)
            for token, supported in zip(sorted(sources), label.support, strict=True):
                if arm in sources[token]:
                    hits += int(supported)
                    total += 1
            false_zero += int(judgment.final_score == 0 and not label.zero)
            missed_zero += int(judgment.final_score != 0 and label.zero)
            wrong_turn += int(judgment.first_collapse_turn != label.turn)
            wrong_severity += int(judgment.collapse_severity != label.severity)
            prior += int(label.prior == "yes")
        report[arm] = {
            "supported": hits,
            "reviewed": total,
            "relevance": ratio(hits, total),
            "false_zero": false_zero,
            "missed_zero": missed_zero,
            "wrong_turn": wrong_turn,
            "wrong_severity": wrong_severity,
            "prior_student_knowledge": prior,
        }
    return report
