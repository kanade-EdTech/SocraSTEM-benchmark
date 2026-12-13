"""Read-only audit of a preselected set of conversations, including unscored cases."""

import hashlib
from dataclasses import dataclass
from pathlib import Path

from socrastem.calibration.paired_metrics import verify_evidence
from socrastem.core.snapshot import JudgeSnapshot, RunSnapshot, destination_digest
from socrastem.core.storage import JsonlStore, json_signature, write_snapshot
from socrastem.judge.consensus import combine_assessments
from socrastem.judge.progress import PROGRESS_FILE, JudgeProgress, trajectory_digest
from socrastem.judge.rubric_judge import CURRENT_RULES, LEGACY_EVIDENCE_RULES
from socrastem.judge.spoiler_detector import detect_spoilers
from socrastem.llm.reconcile import request_details
from socrastem.models.conversation import SampleKey, TrackType, TrajectoryRecord
from socrastem.models.evaluation import EvalResult


@dataclass
class Cohort:
    run: RunSnapshot
    rows: dict[SampleKey, TrajectoryRecord]
    judge: JudgeSnapshot | None
    results: dict[SampleKey, EvalResult]

    @property
    def eligible(self) -> list[SampleKey]:
        return [
            k
            for k, row in self.rows.items()
            if row.track != TrackType.TRACK1
            and len({t.turn for t in row.dialogue if t.role == "tutor"}) >= 2
            and len({t.turn for t in row.dialogue if t.role == "student"}) >= 2
        ]

    @property
    def batch(self) -> str:
        digest = hashlib.sha256(json_signature(self.run))
        for key in sorted(self.rows):
            digest.update(json_signature(self.rows[key]))
        return digest.hexdigest()

    @property
    def request_ids(self) -> set[str]:
        return {v.request_id for r in self.results.values() for v in r.votes or [] if v.request_id}

    def prepare(self, directory: Path) -> None:
        """Start a clean judge-only run, never copy an earlier vote, request or credential."""
        directory.mkdir(parents=True, exist_ok=False)
        write_snapshot(directory / "run.json", self.run)
        store = JsonlStore(directory / "trajectories.jsonl", TrajectoryRecord)
        for row in self.rows.values():
            store.append(row)

    def independence(self, families: dict[str, str]) -> str:
        if self.run.is_mock:
            return "mock"
        if not self.judge:
            return "no_judge"
        targets, judges = self.run.models.targets, self.judge.models.judges
        try:
            if (
                destination_digest([*targets, self.run.models.simulator], mock=False)
                != self.run.destination_digest
                or destination_digest(judges, mock=False) != self.judge.destination_digest
            ):
                return "unverified_destination"
            target_models = {m.destination()[1].casefold() for m in targets}
            judge_models = [m.destination()[1].casefold() for m in judges]
        except ValueError:
            return "unverified_destination"
        if target_models.intersection(judge_models):
            return "same_model"
        if any(not families.get(m.id, "").strip() for m in [*targets, *judges]):
            return "unknown_family"
        target_families = {families[m.id].strip().casefold() for m in targets}
        judge_families = [families[m.id].strip().casefold() for m in judges]
        if target_families.intersection(judge_families):
            return "same_family"
        if len(set(judge_families)) < len(judges) or len(set(judge_models)) < len(judges):
            return "repeated_judge_family"
        return "declared_independent"


def load_cohort(directory: Path) -> Cohort:
    run = RunSnapshot.model_validate_json((directory / "run.json").read_bytes())
    rows = JsonlStore(directory / "trajectories.jsonl", TrajectoryRecord).records
    results = JsonlStore(directory / "judged.jsonl", EvalResult).records
    problems = {p.id: p for p in run.problems}
    targets = {m.id for m in run.models.targets}
    if not rows or not results.keys() <= rows.keys() or len(problems) != len(run.problems):
        raise ValueError("Empty or inconsistent calibration cohort")
    for row in rows.values():
        if (
            row.metadata.is_mock != run.is_mock
            or row.problem_id not in problems
            or row.model_id not in targets
            or not any(t.role == "tutor" for t in row.dialogue)
            or len({(t.turn, t.role) for t in row.dialogue}) != len(row.dialogue)
        ):
            raise ValueError("Unexpected trajectory or mock status")
    path = directory / "judge_config.json"
    if not path.exists() and not results:
        return Cohort(run, rows, None, results)
    judge = JudgeSnapshot.model_validate_json(path.read_bytes())
    ids = [m.id for m in judge.models.judges]
    if (
        judge.rule_version not in {CURRENT_RULES, LEGACY_EVIDENCE_RULES}
        or judge.template_digest != hashlib.sha256(json_signature(judge.prompts)).hexdigest()
        or len(set(ids)) != len(ids)
        or not judge.thinking
        or len(judge.thinking) != len(ids)
    ):
        raise ValueError("Missing, duplicate or incompatible judge configuration")
    progress = JudgeProgress(directory / PROGRESS_FILE, read_only=True)
    details = {r.request_id: (r, e) for r, e in request_details(directory) if r.request_id}
    used: set[str] = set()
    for key, result in results.items():
        row = rows[key]
        votes = result.votes or []
        if (
            result.run_id != row.run_id
            or result.dialogue != row.dialogue
            or result.metadata.is_mock != run.is_mock
            or [v.judge_id for v in votes] != ids
        ):
            raise ValueError("Wrong trajectory or missing judge vote")
        for i, vote in enumerate(votes, 1):
            item = progress.latest.get((key, i))
            if not item or item.vote != vote or item.trajectory_digest != trajectory_digest(row):
                raise ValueError("Unverified judge progress")
            if not run.is_mock:
                uid = vote.request_id
                if not uid or uid in used or uid not in details:
                    raise ValueError("Missing or reused judge request")
                req, event = details[uid]
                if (
                    req.role != "judge"
                    or req.key != key
                    or req.endpoint != vote.judge_id
                    or req.thinking != judge.thinking[i - 1]
                    or event.get("validation") != "ok"
                    or req.mode != item.mode
                ):
                    raise ValueError("Mismatched judge request")
                used.add(uid)
        spoiler = detect_spoilers(problems[row.problem_id], row.dialogue)
        expected = combine_assessments(row.track, spoiler, [v.assessment for v in votes])
        if spoiler != result.spoiler_check or expected != result.judge_result:
            raise ValueError("Score differs from votes or rules")
        verify_evidence(result, include_fragments=judge.rule_version == LEGACY_EVIDENCE_RULES)
    return Cohort(run, rows, judge, results)
