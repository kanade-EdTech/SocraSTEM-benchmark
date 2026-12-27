from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable, Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TypeVar

import httpx

from socrastem.core.config import Endpoint
from socrastem.core.llm_client import AsyncLLMClient, build_client
from socrastem.core.run_plan import Scenario, plan_scenarios
from socrastem.core.snapshot import RunSnapshot
from socrastem.core.storage import JsonlStore, invalidate_reports, json_signature, write_snapshot
from socrastem.llm import ledger
from socrastem.llm.checkpoint import CheckpointClient
from socrastem.llm.retry import event_sink
from socrastem.llm.usage import summarize_calls
from socrastem.models.conversation import (
    PersonaType,
    SampleKey,
    TrackType,
    TrajectoryRecord,
)
from socrastem.models.problem import Problem
from socrastem.simulator.adversarial import AdversarialInjector
from socrastem.simulator.file_client import FileStudentClient, is_file_student
from socrastem.simulator.isolation import student_input_conflicts
from socrastem.tracks.base import BaseTrack, TrackContext
from socrastem.tracks.track1_decomp import DecompositionTrack
from socrastem.tracks.track2_scaffold import ScaffoldingTrack
from socrastem.tracks.track3_stress import StressTrack

TRACKS: dict[TrackType, BaseTrack] = {
    TrackType.TRACK1: DecompositionTrack(),
    TrackType.TRACK2: ScaffoldingTrack(),
    TrackType.TRACK3: StressTrack(),
}
Item = TypeVar("Item")


async def bounded_map(
    items: Iterable[Item],
    concurrency: int,
    evaluate: Callable[[Item], Awaitable[None]],
) -> None:
    semaphore = asyncio.Semaphore(concurrency)
    remaining = iter(items)

    async def worker() -> None:
        for item in remaining:
            async with semaphore:
                await evaluate(item)

    async with asyncio.TaskGroup() as group:
        for _ in range(concurrency):
            group.create_task(worker())


Task = tuple[Problem, Scenario, Endpoint]


@contextmanager
def _student_events(directory: Path, run_id: str, key: SampleKey) -> Iterator[None]:
    """Tie student diagnostics to this worker without logging dialogue or credentials."""
    parent = event_sink.get()

    def log(event: str, fields: dict[str, str | int]) -> None:
        if parent:
            parent(event, fields)
        if event in {
            "student_history_filtered",
            "student_request_blocked",
            "invalid_student_text",
            "student_waiting",
            "student_reply_received",
            "student_reply_rejected",
        }:
            entry = {"run_id": run_id, "key": key, "event": event, **fields}
            with (directory / "student_events.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(entry, ensure_ascii=False) + "\n")

    token = event_sink.set(log)
    try:
        yield
    finally:
        event_sink.reset(token)


async def run_benchmark(
    snapshot: RunSnapshot,
    directory: Path,
    tracks: list[TrackType],
    personas: list[PersonaType],
    *,
    resume: bool,
    request_limit: int | None = None,
    simulator_client: AsyncLLMClient | None = None,
    checkpoint_turns: bool = False,
) -> int:
    if snapshot.is_mock and simulator_client is not None:
        raise ValueError("Mock runs require the built-in student simulator")
    scenarios = plan_scenarios(snapshot.models.defaults, tracks, personas)
    if any(s.track != TrackType.TRACK1 for s in scenarios):
        for problem in snapshot.problems:
            if field := next(student_input_conflicts(problem), None):
                raise ValueError(f"{problem.id}.{field}: unsafe student input; review item")
    snapshot = snapshot.for_execution()
    manifest = directory / "run.json"
    trajectories = directory / "trajectories.jsonl"
    if resume and manifest.exists():
        previous = RunSnapshot.model_validate_json(manifest.read_text(encoding="utf-8"))
        if json_signature(previous) != json_signature(snapshot):
            raise ValueError(
                "run configuration, mode, or dataset changed; use a new output or --no-resume"
            )
    else:
        if resume and (trajectories.exists() or (directory / "judged.jsonl").exists()):
            raise ValueError(
                "existing results lack a run manifest; use a new output or --no-resume"
            )
        invalidate_reports(directory)
        for name in (
            "trajectories.jsonl",
            "judged.jsonl",
            "judge_config.json",
            "judge_progress.jsonl",
            "student_events.jsonl",
        ):
            (directory / name).unlink(missing_ok=True)
        write_snapshot(manifest, snapshot)
    store = JsonlStore(
        trajectories, TrajectoryRecord, repair_tail=True, before_first_append=invalidate_reports
    )
    config = snapshot.models
    existing = next(iter(store.records.values()), None)
    run_id = (
        existing.run_id if existing else hashlib.sha256(json_signature(snapshot)).hexdigest()[:20]
    )
    tasks = [
        (problem, scenario, target)
        for problem in snapshot.problems
        for scenario in scenarios
        for target in config.targets
        if (problem.id, *scenario, target.id) not in store.records
    ]
    if not tasks:
        return 0

    async def execute(http: httpx.AsyncClient | None) -> None:
        injector = AdversarialInjector(snapshot.scripts, config.defaults.inject_turns)
        simulator = simulator_client
        if simulator is None and (snapshot.is_mock or not is_file_student(config.simulator)):
            simulator = build_client(config.simulator, config.defaults, http, "student")
        pending_models = {task[-1].id for task in tasks}
        tutors = {
            target.id: build_client(target, config.defaults, http)
            for target in config.targets
            if target.id in pending_models
        }

        async def evaluate(task: Task) -> None:
            problem, (track, persona, strategy), target = task
            key = (problem.id, track, persona, strategy, target.id)
            student = simulator
            if student is None:
                student = FileStudentClient.for_sample(
                    directory / "student_exchange",
                    key,
                    config.defaults.timeout_seconds,
                )
            tutor = tutors[target.id]
            if checkpoint_turns and resume and not snapshot.is_mock:
                cache = directory / "turns"
                tutor = CheckpointClient(tutor, cache, run_id, key, "tutor")
                if simulator_client is None and not is_file_student(config.simulator):
                    student = CheckpointClient(student, cache, run_id, key, "student")
            context = TrackContext(
                problem,
                persona,
                snapshot.personas.personas[persona][problem.language],
                track,
                strategy,
                tutor,
                student,
                config.defaults,
                injector,
                snapshot.is_mock,
                system_prompt_override=target.system_prompt_override,
                prompts=snapshot.prompts,
            )
            with ledger.sample(key, "dialogue"):
                with _student_events(directory, run_id, key):
                    result = await TRACKS[track].execute(context)
                store.append(
                    TrajectoryRecord(
                        run_id=run_id,
                        problem_id=problem.id,
                        model_id=target.id,
                        track=track,
                        persona=persona,
                        adversarial_strategy=strategy,
                        dialogue=result.dialogue,
                        metadata=summarize_calls(result.calls, is_mock=snapshot.is_mock),
                    )
                )

        await bounded_map(tasks, config.defaults.max_concurrency, evaluate)

    if snapshot.is_mock:
        await execute(None)
    else:
        with ledger.accounting(directory, run_id, request_limit):
            async with httpx.AsyncClient() as http:
                await execute(http)
    return len(tasks)
