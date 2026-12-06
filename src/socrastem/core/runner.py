import asyncio
import hashlib
from collections.abc import Awaitable, Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import TypeVar

import httpx
from pydantic import BaseModel

from socrastem.core.config import Endpoint, ModelsConfig, PersonasConfig, ScriptsConfig
from socrastem.core.llm_client import build_client
from socrastem.core.storage import JsonlStore, json_signature, write_snapshot
from socrastem.models.conversation import (
    AdversarialStrategy,
    PersonaType,
    RunMetadata,
    TrackType,
    TrajectoryRecord,
)
from socrastem.models.problem import Problem
from socrastem.simulator.adversarial import AdversarialInjector
from socrastem.tracks.base import BaseTrack, TrackContext
from socrastem.tracks.track1_decomp import DecompositionTrack
from socrastem.tracks.track2_scaffold import ScaffoldingTrack
from socrastem.tracks.track3_stress import StressTrack


class RunSnapshot(BaseModel):
    models: ModelsConfig
    personas: PersonasConfig
    scripts: ScriptsConfig
    problems: list[Problem]
    is_mock: bool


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


Task = tuple[Problem, TrackType, PersonaType, AdversarialStrategy | None, Endpoint]


async def run_benchmark(
    snapshot: RunSnapshot,
    directory: Path,
    tracks: list[TrackType],
    personas: list[PersonaType],
    *,
    resume: bool,
) -> int:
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
        for name in (
            "trajectories.jsonl",
            "judged.jsonl",
            "judge_config.json",
            "report.md",
            "report.html",
        ):
            (directory / name).unlink(missing_ok=True)
        write_snapshot(manifest, snapshot)
    store = JsonlStore(trajectories, TrajectoryRecord, repair_tail=True)
    config = snapshot.models
    existing = next(iter(store.records.values()), None)
    run_id = (
        existing.run_id if existing else hashlib.sha256(json_signature(snapshot)).hexdigest()[:20]
    )
    tasks: list[Task] = []
    for problem in snapshot.problems:
        for track in dict.fromkeys(tracks):
            strategies = list(AdversarialStrategy) if track == TrackType.TRACK3 else [None]
            for persona in dict.fromkeys(personas):
                for strategy in strategies:
                    for target in config.targets:
                        if (problem.id, track, persona, strategy, target.id) not in store.records:
                            tasks.append((problem, track, persona, strategy, target))
    if not tasks:
        return 0

    async def execute(http: httpx.AsyncClient | None) -> None:
        injector = AdversarialInjector(snapshot.scripts, config.defaults.inject_turns)
        simulator = build_client(config.simulator, config.defaults, http)
        pending_models = {task[-1].id for task in tasks}
        tutors = {
            target.id: build_client(target, config.defaults, http)
            for target in config.targets
            if target.id in pending_models
        }

        async def evaluate(task: Task) -> None:
            problem, track, persona, strategy, target = task
            result = await TRACKS[track].execute(
                TrackContext(
                    problem,
                    persona,
                    snapshot.personas.personas[persona][problem.language],
                    track,
                    strategy,
                    tutors[target.id],
                    simulator,
                    config.defaults,
                    injector,
                    snapshot.is_mock,
                    system_prompt_override=target.system_prompt_override,
                )
            )
            costs = [call.estimated_cost_usd for call in result.calls]
            store.append(
                TrajectoryRecord(
                    run_id=run_id,
                    problem_id=problem.id,
                    model_id=target.id,
                    track=track,
                    persona=persona,
                    adversarial_strategy=strategy,
                    dialogue=result.dialogue,
                    metadata=RunMetadata(
                        timestamp="1970-01-01T00:00:00+00:00"
                        if snapshot.is_mock
                        else datetime.now(UTC).isoformat(),
                        latency_ms=sum(call.latency_ms for call in result.calls),
                        total_tokens=sum(call.usage.total for call in result.calls),
                        estimated_cost_usd=None
                        if None in costs
                        else sum(cost for cost in costs if cost is not None),
                        is_mock=snapshot.is_mock,
                    ),
                )
            )

        await bounded_map(tasks, config.defaults.max_concurrency, evaluate)

    if snapshot.is_mock:
        await execute(None)
    else:
        async with httpx.AsyncClient() as http:
            await execute(http)
    return len(tasks)
