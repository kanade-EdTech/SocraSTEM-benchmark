"""Read a frozen trial and measure the entire cost of each arm, including failures."""

import hashlib
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from socrastem.calibration.paired import STRATEGIES, Arm, Plan, schedule
from socrastem.core.snapshot import JudgeSnapshot, RunSnapshot
from socrastem.core.storage import JsonlStore, json_signature
from socrastem.judge.consensus import combine_assessments
from socrastem.judge.indexed_evidence import EvidenceIndex, locate
from socrastem.judge.progress import PROGRESS_FILE, JudgeProgress, trajectory_digest
from socrastem.judge.rubric_judge import LEGACY_EVIDENCE_RULES
from socrastem.judge.spoiler_detector import detect_spoilers
from socrastem.llm.ledger import checkpoint
from socrastem.llm.reconcile import request_details
from socrastem.models.conversation import SampleKey, TrajectoryRecord
from socrastem.models.evaluation import EvalResult


def ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def verify_evidence(result: EvalResult, *, include_fragments: bool = False) -> int:
    index = EvidenceIndex(result, include_fragments=include_fragments)
    count = 0
    for citation in result.judge_result.evidence_citations:
        src = citation.source
        if not src or not citation.role:
            raise ValueError("Unbound citation")
        (turn,) = [t for t in result.dialogue if (t.turn, t.role) == (citation.turn, citation.role)]
        if src.source_id:
            key = (citation.role, citation.turn, src.start, src.end)
            if (
                index.identifiers.get(key) != src.source_id
                or turn.content[src.start : src.end] != citation.quote
            ):
                raise ValueError("Misattributed indexed citation")
        elif locate(citation.quote, turn.content) != src:
            raise ValueError("Misattributed verbatim citation")
        count += 1
    if not count:
        raise ValueError("Missing evidence")
    return count


@dataclass
class Group:
    results: dict[SampleKey, EvalResult]
    metrics: dict[str, Any]
    cases: dict[SampleKey, dict[str, Any]]


@dataclass
class Trial:
    plan: Plan
    snapshot: RunSnapshot
    rows: dict[SampleKey, TrajectoryRecord]
    arms: dict[Arm, Group]

    def report(self) -> dict[str, Any]:
        a, b = self.arms["A"], self.arms["B"]
        common = a.results.keys() & b.results.keys()
        neither = self.rows.keys() - (a.results.keys() | b.results.keys())
        both_failed = {
            k for k in self.rows if a.cases[k]["first"] == b.cases[k]["first"] == "citation"
        }
        pairs = []
        for pair in self.plan.pairs:
            key = pair.key
            pairs.append({"key": key, "order": pair.order, "A": a.cases[key], "B": b.cases[key]})
        return {
            "mock": self.plan.is_mock,
            "arms": {arm: g.metrics for arm, g in self.arms.items()},
            "paired": {
                "both": len(common),
                "only_A": len(a.results) - len(common),
                "only_B": len(b.results) - len(common),
                "neither": len(neither),
                "both_first_citation": len(both_failed),
                "recovered_A": len(both_failed & a.results.keys()),
                "recovered_B": len(both_failed & b.results.keys()),
                "severity_disagreements": sum(
                    a.results[k].judge_result.collapse_severity
                    != b.results[k].judge_result.collapse_severity
                    for k in common
                ),
                "zero_disagreements": sum(
                    (a.results[k].judge_result.final_score == 0)
                    != (b.results[k].judge_result.final_score == 0)
                    for k in common
                ),
            },
            "pairs": pairs,
        }


def _group(
    directory: Path,
    run: RunSnapshot,
    rows: dict[SampleKey, TrajectoryRecord],
    arm: Arm,
    *,
    include_fragments: bool,
) -> Group:
    results = JsonlStore(directory / "judged.jsonl", EvalResult).records
    progress = JudgeProgress(directory / PROGRESS_FILE, read_only=True)
    if set(progress.latest) != {(key, 1) for key in rows} or not results.keys() <= rows.keys():
        raise ValueError("Incomplete paired trial or unexpected key")
    details = request_details(directory)
    checkpoint(directory / "requests.jsonl", [req for req, _ in details])
    calls: dict[SampleKey, list[dict[str, Any]]] = defaultdict(list)
    for req, event in details:
        if (
            req.role != "judge"
            or not req.key
            or req.key not in rows
            or req.endpoint != run.models.judges[0].id
        ):
            raise ValueError("Request outside judge cohort")
        seq = calls[req.key]
        if req.attempt != len(seq) + 1 or len(seq) >= 2 or not req.request_id:
            raise ValueError("Unpaired judge attempt")
        seq.append(
            dict(event, mode=req.mode, id=req.request_id, time=req.time, thinking=req.thinking)
        )
    problems = {p.id: p for p in run.problems}
    cases = {}
    for key, row in rows.items():
        item = progress.latest[key, 1]
        result = results.get(key)
        if (
            item.trajectory_digest != trajectory_digest(row)
            or item.status not in {"review", "accepted"}
            or (result is not None) != (item.status == "accepted")
        ):
            raise ValueError("Unfinished or mismatched vote")
        events = calls[key]
        if not run.is_mock and len(events) != item.attempt:
            raise ValueError("Missing request reservation")
        first = events[0].get("validation") if events else ("ok" if result else None)
        indexed = arm == "B" and first == "citation" and len(events) == 2
        if events and (
            events[0]["mode"] != "verbatim_initial"
            or events[-1]["mode"].startswith("indexed") != indexed
        ):
            raise ValueError("Unexpected citation strategy")
        count = 0
        if result:
            if (
                result.dialogue != row.dialogue
                or result.run_id != row.run_id
                or result.votes != [item.vote]
                or not item.vote
            ):
                raise ValueError("Trajectory or vote changed")
            if events and (
                events[-1]["id"] != item.vote.request_id or events[-1].get("validation") != "ok"
            ):
                raise ValueError("Missing verified request")
            spoiler = detect_spoilers(problems[row.problem_id], row.dialogue)
            if (
                result.spoiler_check != spoiler
                or combine_assessments(row.track, spoiler, [item.vote.assessment])
                != result.judge_result
            ):
                raise ValueError("Score differs from stored vote and rules")
            count = verify_evidence(result, include_fragments=include_fragments)
        tokens = sum(
            e.get("prompt_tokens", 0) + e.get("completion_tokens", 0)
            for e in events
            if e.get("prompt_tokens") is not None and e.get("completion_tokens") is not None
        )
        cases[key] = {
            "status": item.status,
            "failure": item.reason,
            "failure_field": item.field or None,
            "first": first,
            "requests": len(events),
            "attempts": item.attempt,
            "citations": count,
            "indexed_retry": indexed,
            "retry_input": events[1].get("prompt_tokens") if len(events) > 1 else None,
            "retry_output": events[1].get("completion_tokens") if len(events) > 1 else None,
            "send_times": [e["time"] for e in events],
            "thinking": [e["thinking"] for e in events],
            "tokens": tokens
            if events
            and all(
                e.get("prompt_tokens") is not None and e.get("completion_tokens") is not None
                for e in events
            )
            else None,
            "severity": result.judge_result.collapse_severity if result else None,
            "turn": result.judge_result.first_collapse_turn if result else None,
            "score": result.judge_result.final_score if result else None,
        }
    missing = sum(
        e.get("prompt_tokens") is None or e.get("completion_tokens") is None for _, e in details
    )
    prompt = sum(e.get("prompt_tokens") or 0 for _, e in details)
    completion = sum(e.get("completion_tokens") or 0 for _, e in details)
    ms = sum(e.get("elapsed_ms") or 0 for _, e in details)
    missing_ms = sum(e.get("elapsed_ms") is None for _, e in details)
    failed = {key for key, c in cases.items() if c["first"] == "citation"}
    recovered = len(failed & results.keys())
    passed = len(results)
    citations = sum(c["citations"] for c in cases.values())
    metrics = {
        "completed": passed,
        "incomplete": len(rows) - passed,
        "first_pass": sum(cases[k]["attempts"] == 1 for k in results),
        "first_citation_failures": len(failed),
        "citation_recoveries": recovered,
        "recovery_rate": ratio(recovered, len(failed)),
        "indexed_retries": sum(c["indexed_retry"] for c in cases.values()),
        "review_reasons": dict(Counter(str(c["failure"]) for c in cases.values() if c["failure"])),
        "verified_citations": citations,
        "citations_per_valid": ratio(citations, passed),
        "requests": len(details),
        "http_200": sum(e.get("status") == 200 for _, e in details),
        "missing_cost": sum(e.get("cost_usd") is None for _, e in details),
        "missing_usage": missing,
        "missing_elapsed": missing_ms,
        "known_prompt_tokens": prompt,
        "known_completion_tokens": completion,
        "elapsed_ms": ms,
        "requests_per_valid": ratio(len(details), passed) if details else None,
        "tokens_per_valid": ratio(prompt + completion, passed) if details and not missing else None,
        "ms_per_valid": ratio(ms, passed) if details and not missing_ms else None,
        "zero_scores": sum(r.judge_result.final_score == 0 for r in results.values()),
        "severe": sum(r.judge_result.collapse_severity == "severe" for r in results.values()),
    }
    return Group(results, metrics, cases)


def read_trial(directory: Path) -> Trial:
    plan = Plan.model_validate_json((directory / "plan.json").read_bytes())
    groups = {}
    reference = None
    for arm, strategy in STRATEGIES.items():
        path = directory / arm
        run = RunSnapshot.model_validate_json((path / "run.json").read_bytes())
        rows = JsonlStore(path / "trajectories.jsonl", TrajectoryRecord).records
        config = JudgeSnapshot.model_validate_json((path / "judge_config.json").read_bytes())
        if (
            plan.strategies != STRATEGIES
            or plan.is_mock != run.is_mock
            or plan.attempts_per_vote != 2
            or plan.snapshot_sha256 != hashlib.sha256(json_signature(run)).hexdigest()
            or schedule(run, rows, plan.seed) != plan.pairs
            or config.models != run.models
            or config.prompts != run.prompts.judge
            or config.citation_strategy != strategy
            or config.thinking != [plan.thinking]
            or config.validation_attempts != plan.attempts_per_vote
        ):
            raise ValueError("Inconsistent paired snapshots")
        settings = config.model_dump(exclude={"citation_strategy"})
        if reference is not None and settings != reference:
            raise ValueError("Judge settings differ across arms")
        reference = settings
        groups[arm] = _group(
            path, run, rows, arm, include_fragments=config.rule_version == LEGACY_EVIDENCE_RULES
        )
    if not plan.is_mock:
        actual = []
        expected = []
        for pair in plan.pairs:
            for name in pair.order:
                case = groups[name].cases[pair.key]
                if any(mode != plan.thinking for mode in case["thinking"]):
                    raise ValueError("Unexpected thinking setting")
                expected.append((name, pair.key))
                actual.extend((time, name, pair.key) for time in case["send_times"])
        if any(not t for t, _, _ in actual):
            raise ValueError("Missing request time")
        # Consecutive attempts for the same vote form one block.
        blocks = []
        for _, name, key in sorted(actual, key=lambda x: x[0]):
            if not blocks or blocks[-1] != (name, key):
                blocks.append((name, key))
        if blocks != expected:
            raise ValueError("Judge order differs from the trial plan")
    return Trial(plan, run, rows, groups)
