"""Batch judging and resumable output management."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import httpx

from socrastem.core.config import JudgePrompts, ModelsConfig, default_prompts
from socrastem.core.llm_client import build_client
from socrastem.core.runner import bounded_map
from socrastem.core.snapshot import JudgeSnapshot, RunSnapshot, destination_digest
from socrastem.core.storage import JsonlStore, invalidate_reports, json_signature, write_snapshot
from socrastem.judge.assessment_validator import validate_assessment as _validate_assessment
from socrastem.judge.progress import PROGRESS_FILE, JudgeProgress
from socrastem.judge.requests import CitationStrategy
from socrastem.judge.spoiler_detector import detect_spoilers
from socrastem.judge.trajectory import InvalidAssessmentError, attempt_limit, judge_trajectory
from socrastem.llm import ledger
from socrastem.llm.openai_compatible import thinking_mode
from socrastem.models.conversation import SampleKey, TrajectoryRecord
from socrastem.models.evaluation import EvalResult

__all__ = ["_validate_assessment", "judge_benchmark", "judge_trajectory"]

LEGACY_EVIDENCE_RULES = "spoiler-v1/consensus-v1/evidence-v2"
CURRENT_RULES = "spoiler-v1/consensus-v1/evidence-v3"


async def judge_benchmark(
    directory: Path,
    snapshot: RunSnapshot,
    config: ModelsConfig,
    *,
    resume: bool,
    prompts: JudgePrompts | None = None,
    validation_attempts: int | None = None,
    indexed_evidence: bool = False,
    citation_strategy: str = "verbatim",
    request_limit: int | None = None,
    only_key: SampleKey | None = None,
) -> int:
    source = JsonlStore(directory / "trajectories.jsonl", TrajectoryRecord, repair_tail=True)
    if only_key is not None and only_key not in source.records:
        raise ValueError("Missing requested trajectory")
    if not source.records:
        raise ValueError("no trajectories to judge")
    output = directory / "judged.jsonl"
    config_file = directory / "judge_config.json"
    strategy = CitationStrategy.INDEXED if indexed_evidence else CitationStrategy(citation_strategy)
    progress_file = directory / PROGRESS_FILE
    manifest = JudgeSnapshot(
        citation_strategy=strategy,
        rule_version=CURRENT_RULES,
        template_digest=hashlib.sha256(
            json_signature(prompts or snapshot.prompts.judge)
        ).hexdigest(),
        validation_attempts=attempt_limit(validation_attempts),
        thinking=["mock" if snapshot.is_mock else thinking_mode(j) for j in config.judges],
        models=config,
        prompts=prompts or snapshot.prompts.judge,
        destination_digest=destination_digest(config.judges, mock=snapshot.is_mock),
    )
    legacy = False
    if resume and (output.exists() or config_file.exists() or progress_file.exists()):
        saved = json.loads(config_file.read_text(encoding="utf-8"))
        if isinstance(saved, dict) and "models" not in saved:
            saved = {"models": saved, "prompts": default_prompts().judge}
        previous = JudgeSnapshot.model_validate(saved)
        legacy = previous.rule_version in (None, LEGACY_EVIDENCE_RULES)
        expected = manifest
        if previous.rule_version is None:
            expected = JudgeSnapshot(
                models=manifest.models,
                prompts=manifest.prompts,
                destination_digest=manifest.destination_digest,
            )
        elif legacy:
            expected = manifest.model_copy(update={"rule_version": LEGACY_EVIDENCE_RULES})
        if json_signature(previous) != json_signature(expected):
            raise ValueError("judge configuration changed; rerun judge with --no-resume")
    else:
        output.unlink(missing_ok=True)
        progress_file.unlink(missing_ok=True)
        invalidate_reports(directory)
        write_snapshot(config_file, manifest)
    store = JsonlStore(
        output, EvalResult, repair_tail=not legacy, before_first_append=invalidate_reports
    )
    problems = {problem.id: problem for problem in snapshot.problems}
    for row in store.records.values():
        if row.spoiler_check != detect_spoilers(problems[row.problem_id], row.dialogue):
            raise ValueError("spoiler rules changed saved judgments; rerun judge with --no-resume")
    selected = source.records.values() if only_key is None else [source.records[only_key]]
    pending = [row for row in selected if row.key not in store.records]
    if pending and legacy:
        raise ValueError("Legacy judge snapshot is read-only; use a separate run directory")
    if not pending:
        return 0
    progress = JudgeProgress(progress_file)
    review: list[str] = []

    targets = {target.id: target for target in snapshot.models.targets}

    async def execute(http: httpx.AsyncClient | None) -> None:
        # Transport and output correction share one durable allowance per judge.
        single = config.defaults.model_copy(update={"retry_attempts": 1})
        clients = [build_client(judge, single, http, "judge") for judge in config.judges]
        exhausted = False

        async def evaluate(row: TrajectoryRecord) -> None:
            nonlocal exhausted
            if exhausted:
                return
            problem = problems[row.problem_id]
            profile = snapshot.personas.personas[row.persona][problem.language]
            behavior = targets[row.model_id].mock_behavior if snapshot.is_mock else None
            try:
                with ledger.sample(row.key, strategy):
                    result = await judge_trajectory(
                        row,
                        problem,
                        profile,
                        clients,
                        config.defaults,
                        behavior,
                        manifest.prompts,
                        validation_attempts=manifest.validation_attempts,
                        judge_ids=[j.id for j in config.judges],
                        citation_strategy=strategy,
                        progress=progress,
                    )
                    store.append(result)
                    for vote in result.votes or ():
                        ledger.include_saved_request(vote.request_id)
            except InvalidAssessmentError as exc:
                review.append(str(exc))
            except ledger.LimitReached:
                # Let already reserved requests finish and persist their votes.
                exhausted = True

        await bounded_map(pending, config.defaults.max_concurrency, evaluate)
        if exhausted:
            raise ledger.LimitReached("Request limit reached")

    if snapshot.is_mock:
        await execute(None)
    else:
        with ledger.accounting(directory, pending[0].run_id, request_limit):
            async with httpx.AsyncClient() as http:
                await execute(http)
    if review:
        raise InvalidAssessmentError(
            f"{len(review)} trajectories require review in {progress_file}. "
            f"Saved {len(pending) - len(review)} new judgments. First failure: {review[0]}"
        )
    return len(pending)
