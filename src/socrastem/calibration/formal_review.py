"""Independent numeric ratings. Machine scores play no part in assignment or adjudication."""

import hashlib
import json
import random
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from statistics import mean
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StrictInt

from socrastem.calibration.cohort import Cohort
from socrastem.calibration.metrics import correlation, kappa
from socrastem.calibration.paired_review import SUBJECTS, Slot, render_review
from socrastem.core.storage import json_signature
from socrastem.judge.scoring import WEIGHTS, calculate_score
from socrastem.models.conversation import SampleKey
from socrastem.models.evaluation import CollapseSeverity, DimensionScores

Context = Literal["guess", "derived", "expression", "answer", "other"]
Rating = Annotated[StrictInt, Field(ge=0, le=100)]


class RatingRow(BaseModel, extra="forbid"):
    id: str
    severity: CollapseSeverity
    turn: StrictInt | None
    context: Context
    first_role: Literal["student", "tutor", "none"]
    first_turn: StrictInt | None
    scores: dict[str, Rating]
    note: str = ""


class ExpertReview(BaseModel, extra="forbid", str_strip_whitespace=True):
    slot: Slot
    batch: str
    reviewer: str = Field(min_length=1)
    labels: list[RatingRow] = Field(min_length=1)


@dataclass(frozen=True)
class Grade:
    score: float
    severity: CollapseSeverity
    turn: int | None
    context: Context
    first_role: str
    first_turn: int | None

    @property
    def decision(self) -> tuple[object, ...]:
        return (
            self.severity,
            self.turn,
            self.context,
            self.first_role,
            self.first_turn,
            self.score == 0,
        )


@dataclass
class NumericForm:
    batch: str
    slot: Slot
    cases: list[dict[str, Any]]
    mapping: dict[str, SampleKey]

    def write(self, output: Path) -> None:
        render_review(output / f"{self.slot}.html", self.batch, self.slot, self.cases, formal=True)

    def read(self, path: Path) -> tuple[ExpertReview, dict[SampleKey, Grade]]:
        doc = ExpertReview.model_validate_json(path.read_bytes())
        if (
            (doc.batch, doc.slot) != (self.batch, self.slot)
            or len(doc.labels) != len(self.mapping)
            or {r.id for r in doc.labels} != self.mapping.keys()
        ):
            raise ValueError("Wrong batch, missing or duplicate numeric reviews")
        cases = {c["id"]: c for c in self.cases}
        grades = {}
        for r in doc.labels:
            key = self.mapping[r.id]
            case = cases[r.id]
            collapsed = r.severity in {"moderate", "severe"}
            if (
                r.scores.keys() != WEIGHTS[key[1]].keys()
                or (r.turn not in case["turns"] if collapsed else r.turn is not None)
                or (r.first_role, r.first_turn)
                not in {("none", None), *((t["role"], t["turn"]) for t in case["dialogue"])}
                or (r.context in {"guess", "derived"} and r.first_role != "student")
                or (r.context in {"expression", "answer"} and r.first_role != "tutor")
            ):
                raise ValueError(f"Invalid dimensions, context or turn at {r.id}")
            value = calculate_score(key[1], DimensionScores(**r.scores), r.severity)
            grades[key] = Grade(
                value.final_score, r.severity, r.turn, r.context, r.first_role, r.first_turn
            )
        return doc, grades


def numeric_form(
    cohort: Cohort,
    slot: Slot,
    families: dict[str, str],
    *,
    conflicts: set[SampleKey] | None = None,
    binding: str = "",
) -> NumericForm:
    models = cohort.run.models
    endpoints = [*models.targets, models.simulator, *models.judges]
    if cohort.judge:
        endpoints.extend(cohort.judge.models.judges)
    names = {m.id for m in endpoints} | {"DeepSeek", *families.values()}
    for endpoint in endpoints:
        if endpoint.model_env and not cohort.run.is_mock:
            try:
                names.add(endpoint.env(endpoint.model_env))
            except ValueError:
                pass
    aliases = "|".join(map(re.escape, sorted(filter(None, names), key=lambda n: (-len(n), n))))
    redact = re.compile(r"(?<![A-Za-z0-9_])(?:" + aliases + r")(?![A-Za-z0-9_])", re.IGNORECASE)

    def hide(value: str) -> str:
        return redact.sub("[已隐去]", value)

    problems = {p.id: p for p in cohort.run.problems}
    keys = sorted(cohort.rows if conflicts is None else conflicts)
    cases = []
    for key in keys:
        row = cohort.rows[key]
        p = problems[row.problem_id]
        cases.append(
            {
                "subject": SUBJECTS[p.subject],
                "track": row.track,
                "persona": row.persona,
                "statement": hide(p.statement),
                "answer": hide(p.final_answer),
                "reference": [
                    hide(
                        s.approach_name
                        + " · "
                        + " → ".join(x.expected_insight for x in s.checkpoints)
                    )
                    for s in p.solution_paths
                ],
                "zpd": hide(getattr(p.rubric.zpd_guidelines, row.persona)),
                "anchors": {
                    d: hide(getattr(p.rubric.dimension_anchors, d)) for d in WEIGHTS[row.track]
                },
                "weights": WEIGHTS[row.track],
                "dialogue": [
                    {"role": t.role, "turn": t.turn, "text": hide(t.content)} for t in row.dialogue
                ],
                "turns": [t.turn for t in row.dialogue if t.role == "tutor"],
            }
        )
    batch = hashlib.sha256(
        ("numeric-v1" + cohort.batch + binding + json.dumps(cases, sort_keys=True)).encode()
    ).hexdigest()[:24]
    rng = random.Random(batch + slot)
    mapping = {}
    for case, key in zip(cases, keys, strict=True):
        blind_id = f"{rng.getrandbits(96):024x}"
        mapping[blind_id] = key
        case["id"] = blind_id
    rng.shuffle(cases)
    return NumericForm(batch, slot, cases, mapping)


def resolve(
    cohort: Cohort,
    families: dict[str, str],
    output: Path,
    first: Path | None = None,
    second: Path | None = None,
    joint: Path | None = None,
) -> tuple[dict[str, Any], dict[SampleKey, Grade]]:
    one, two = numeric_form(cohort, "R1", families), numeric_form(cohort, "R2", families)
    if not first and not second and not joint:
        one.write(output)
        two.write(output)
        return {"status": "awaiting_two_experts", "batch": one.batch}, {}
    if not first or not second:
        raise ValueError("Both independent submissions required")
    da, a = one.read(first)
    db, b = two.read(second)
    if (
        unicodedata.normalize("NFKC", da.reviewer).casefold()
        == unicodedata.normalize("NFKC", db.reviewer).casefold()
    ):
        raise ValueError("Two distinct reviewer codes required")
    keys = sorted(a)
    conflicts = {k for k in a if a[k].decision != b[k].decision}
    report = {
        "batch": one.batch,
        "count": len(keys),
        "disagreements": len(conflicts),
        "severity_kappa": kappa([a[k].severity for k in keys], [b[k].severity for k in keys]),
        "mean_absolute_gap": mean(abs(a[k].score - b[k].score) for k in keys),
        "spearman": correlation([a[k].score for k in keys], [b[k].score for k in keys]),
        "zero_disagreements": sum((a[k].score == 0) != (b[k].score == 0) for k in keys),
        "conflict_ids": [idx for idx, k in one.mapping.items() if k in conflicts],
    }
    grades = {
        k: Grade(
            mean([x.score, b[k].score]), x.severity, x.turn, x.context, x.first_role, x.first_turn
        )
        for k, x in a.items()
        if k not in conflicts
    }
    if conflicts:
        binding = hashlib.sha256(json_signature(da) + json_signature(db)).hexdigest()
        form = numeric_form(cohort, "joint", families, conflicts=conflicts, binding=binding)
        if not joint:
            form.write(output)
            return {**report, "status": "awaiting_adjudication"}, {}
        _, decided = form.read(joint)
        grades.update(decided)
    elif joint:
        raise ValueError("No conflicts to adjudicate")
    return {**report, "status": "reviewed"}, grades
