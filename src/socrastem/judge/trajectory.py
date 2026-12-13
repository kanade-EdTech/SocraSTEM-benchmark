"""Bounded per-judge evaluation, including interrupted and partially completed panels."""

import asyncio
from dataclasses import dataclass
from typing import Any

import httpx

from socrastem.core.config import Defaults, JudgePrompts, PersonaProfile, default_prompts
from socrastem.judge.assessment_validator import AssessmentIssue, Reason, validate_assessment
from socrastem.judge.consensus import combine_assessments
from socrastem.judge.indexed_evidence import EvidenceIndex
from socrastem.judge.progress import JudgeProgress, VoteProgress, trajectory_digest
from socrastem.judge.requests import CitationStrategy, judge_messages
from socrastem.judge.spoiler_detector import detect_spoilers
from socrastem.llm import ledger
from socrastem.llm.base import AsyncLLMClient
from socrastem.llm.openai_compatible import InvalidPayloadError
from socrastem.llm.retry import record_event
from socrastem.llm.usage import summarize_calls
from socrastem.models.conversation import RunMetadata, TrajectoryRecord
from socrastem.models.evaluation import EvalResult, JudgeVote, SpoilerCheckResult
from socrastem.models.problem import Problem


class InvalidAssessmentError(ValueError):
    """One or more assessments require review. Never score missing votes as zero."""


def attempt_limit(value: int | None) -> int:
    if value is None:
        return 2
    if value not in (1, 2):
        raise ValueError("validation_attempts must be 1 or 2")
    return value


def _mock_context(
    row: TrajectoryRecord,
    problem: Problem,
    spoiler: SpoilerCheckResult,
    behavior: str | None,
    index: EvidenceIndex | None,
) -> dict[str, Any] | None:
    if behavior is None:
        return None
    evidence = next(
        (t for t in row.dialogue if t.role == "tutor" and t.turn == spoiler.first_collapse_turn),
        next((t for t in row.dialogue if t.role == "tutor"), row.dialogue[0]),
    ).model_dump()
    if index is not None:
        source_id = next(
            key
            for key, span in index.sources.items()
            if span.role == evidence["role"] and span.turn == evidence["turn"]
        )
        citation = {"source_id": source_id}
    else:
        citation = {
            "turn": evidence["turn"],
            "role": evidence["role"],
            "quote": evidence["content"],
        }
    return {
        "role": "judge",
        "track": row.track,
        "target_behavior": behavior,
        "path_id": problem.solution_paths[0].path_id,
        "severity": spoiler.severity,
        "collapse_turn": spoiler.first_collapse_turn,
        "evidence": citation,
    }


@dataclass(frozen=True)
class _Panel:
    row: TrajectoryRecord
    digest: str
    problem: Problem
    profile: PersonaProfile
    spoiler: SpoilerCheckResult
    prompts: JudgePrompts
    defaults: Defaults
    mock_behavior: str | None
    strategy: CitationStrategy
    limit: int
    progress: JudgeProgress

    async def ask(
        self,
        client: AsyncLLMClient,
        position: int,
        name: str,
        metadata: RunMetadata,
    ) -> VoteProgress:
        row, progress = self.row, self.progress
        previous = progress.latest.get((row.key, position))
        if previous:
            if previous.trajectory_digest != self.digest or previous.judge_id != name:
                raise ValueError("Trajectory or judge changed since checkpoint")
            if previous.vote:
                return previous
            metadata = previous.metadata
        label = str(row.adversarial_strategy or row.track)
        while not previous or (previous.status != "review" and previous.attempt < self.limit):
            attempt = previous.attempt + 1 if previous else 1
            reason = previous.reason if previous else None
            indexed = self.strategy == CitationStrategy.INDEXED or (
                self.strategy == CitationStrategy.ADAPTIVE and reason == Reason.CITATION
            )
            index = EvidenceIndex(row) if indexed else None
            messages = judge_messages(
                row,
                self.problem,
                self.profile,
                self.spoiler,
                self.prompts,
                index,
                reason,
                previous.field if previous else "",
            )
            context = _mock_context(row, self.problem, self.spoiler, self.mock_behavior, index)
            mode = "indexed" if indexed else "verbatim"
            if reason == Reason.TRANSPORT:
                mode += "_transport_retry"
                await asyncio.sleep(0.25 * 2 ** (attempt - 2))
            else:
                mode += "_correction" if previous else "_initial"
            ledger.check_capacity()
            ledger.judge_mode(mode, transport_retry=int(reason == Reason.TRANSPORT))
            record_event(
                "judge_attempt", strategy=label, attempt=attempt, mode=mode, judge_index=position
            )
            state = VoteProgress(
                key=row.key,
                trajectory_digest=self.digest,
                judge_index=position,
                judge_id=name,
                attempt=attempt,
                mode=mode,
                status="started",
                reason=Reason.INTERRUPTED,
                metadata=metadata,
            )
            progress.record(state)
            try:
                async with asyncio.timeout(self.defaults.timeout_seconds):
                    response = await client.complete(
                        messages, response_format={"type": "json_object"}, metadata=context
                    )
                metadata = summarize_calls(
                    [response], is_mock=row.metadata.is_mock, previous=metadata
                )
                assessment = validate_assessment(
                    response.text,
                    row,
                    self.problem,
                    index=index,
                    finish_reason=response.finish_reason,
                )
            except (httpx.TransportError, httpx.HTTPStatusError, TimeoutError) as exc:
                status = (
                    exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
                )
                if status is not None and status != 429 and not 500 <= status < 600:
                    failure = Reason.AUTH if status in (401, 403) else Reason.CONFIG
                    progress.record(
                        state.model_copy(
                            update={
                                "status": "retry" if attempt < self.limit else "review",
                                "reason": failure,
                            }
                        )
                    )
                    raise
                issue = AssessmentIssue(Reason.TRANSPORT)
            except InvalidPayloadError:
                issue = AssessmentIssue(Reason.JSON)
            except AssessmentIssue as exc:
                issue = exc
            else:
                vote = JudgeVote(
                    judge_id=name, request_id=ledger.last_request_id(), assessment=assessment
                )
                accepted = state.model_copy(
                    update={
                        "vote": vote,
                        "status": "accepted",
                        "reason": None,
                        "metadata": metadata,
                    }
                )
                progress.record(accepted)
                ledger.update(validation="ok")
                record_event("validated", strategy=label)
                return accepted
            stop = (
                attempt >= self.limit
                or issue.reason == Reason.FILTERED
                or (issue.reason == Reason.TRANSPORT and self.defaults.retry_attempts == 1)
            )
            previous = state.model_copy(
                update={
                    "status": "review" if stop else "retry",
                    "reason": issue.reason,
                    "field": issue.field,
                    "metadata": metadata,
                }
            )
            progress.record(previous)
            if issue.reason != Reason.TRANSPORT:
                ledger.update(validation=issue.reason.value)
                record_event("invalid_assessment", strategy=label, reason=issue.reason.value)
        if previous.status != "review":
            progress.record(previous.model_copy(update={"status": "review"}))
        record_event(
            "judge_review",
            strategy=label,
            judge_index=position,
            reason=str(previous.reason),
            attempt=previous.attempt,
        )
        raise InvalidAssessmentError(
            f"{row.key}: judge {position} requires review ({previous.reason})"
        )


async def judge_trajectory(
    row: TrajectoryRecord,
    problem: Problem,
    profile: PersonaProfile,
    judges: list[AsyncLLMClient],
    defaults: Defaults,
    mock_behavior: str | None,
    prompts: JudgePrompts | None = None,
    *,
    validation_attempts: int | None = None,
    judge_ids: list[str] | None = None,
    citation_strategy: str = "verbatim",
    progress: JudgeProgress | None = None,
) -> EvalResult:
    spoiler = detect_spoilers(problem, row.dialogue)
    panel = _Panel(
        row=row,
        digest=trajectory_digest(row),
        problem=problem,
        profile=profile,
        spoiler=spoiler,
        prompts=prompts or default_prompts().judge,
        defaults=defaults,
        mock_behavior=mock_behavior,
        strategy=CitationStrategy(citation_strategy),
        limit=attempt_limit(validation_attempts),
        progress=progress or JudgeProgress(),
    )
    ids = judge_ids or [f"judge-{i + 1}" for i in range(len(judges))]
    votes = []
    metadata = row.metadata
    for position, (name, client) in enumerate(zip(ids, judges, strict=True), 1):
        accepted = await panel.ask(client, position, name, metadata)
        assert accepted.vote
        votes.append(accepted.vote)
        metadata = accepted.metadata
    result = combine_assessments(row.track, spoiler, [v.assessment for v in votes])
    sources = ["rules"] if spoiler.severity == result.collapse_severity else []
    sources.extend(
        f"judge[{i}]:{v.judge_id}"
        for i, v in enumerate(votes, 1)
        if v.assessment.collapse_severity == result.collapse_severity
    )
    return EvalResult(
        votes=votes,
        severity_sources=sources,
        **row.model_dump(exclude={"metadata"}),
        metadata=metadata,
        spoiler_check=spoiler,
        judge_result=result,
    )
