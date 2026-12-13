"""Small live runs over public development problems, using the standard runner and judge."""

import os
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

from socrastem.core.config import (
    Defaults,
    Endpoint,
    ModelsConfig,
    PersonasConfig,
    PromptsConfig,
    ScriptsConfig,
    load_config,
)
from socrastem.core.llm_client import AsyncLLMClient
from socrastem.core.run_plan import plan_scenarios
from socrastem.core.runner import run_benchmark
from socrastem.core.snapshot import RunSnapshot
from socrastem.core.storage import JsonlStore, lock_output
from socrastem.judge.rubric_judge import judge_benchmark
from socrastem.models.conversation import PersonaType, TrackType, TrajectoryRecord
from socrastem.models.evaluation import EvalResult
from socrastem.models.problem import load_problems
from socrastem.reporting.report_gen import generate_reports


@contextmanager
def session_key(name: str | None, token: str) -> Iterator[None]:
    """Scope the configured credential to one job in the single-job desktop process."""
    if not name or not token:
        raise ValueError("Missing API key or api_key_env")
    previous = os.environ.get(name)
    os.environ[name] = token
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = previous


def request_limit(count: int, tracks: Sequence[TrackType], persona: PersonaType) -> int:
    defaults = Defaults(retry_attempts=1)
    scenarios = plan_scenarios(defaults, tracks, [persona])
    return count * sum(
        2 if s.track == TrackType.TRACK1 else 2 * defaults.max_turns + 1 for s in scenarios
    )


async def run_pilot(
    root: Path,
    output: Path,
    tutor: Endpoint,
    simulator: Endpoint,
    judge: Endpoint,
    count: int,
    tracks: list[TrackType],
    persona: PersonaType,
    progress: Callable[[str], None],
    *,
    simulator_client: AsyncLLMClient | None = None,
) -> None:
    config = root / "configs"
    problems = load_problems(root / "data/dev")
    if not 1 <= count <= len(problems) or not tracks:
        raise ValueError("Invalid pilot selection")
    defaults = Defaults(max_concurrency=1, retry_attempts=1, max_tokens=8192, timeout_seconds=120)
    models = ModelsConfig(targets=[tutor], simulator=simulator, judges=[judge], defaults=defaults)
    snapshot = RunSnapshot(
        models=models,
        personas=load_config(config / "personas.yaml", PersonasConfig),
        scripts=load_config(config / "adversarial_scripts.yaml", ScriptsConfig),
        prompts=load_config(config / "prompts.yaml", PromptsConfig),
        problems=problems[:count],
        is_mock=False,
    )
    expected = count * len(plan_scenarios(defaults, tracks, [persona]))
    with lock_output(output):
        progress("正在生成对话")
        await run_benchmark(
            snapshot, output, tracks, [persona], resume=True, simulator_client=simulator_client
        )
        source = JsonlStore(output / "trajectories.jsonl", TrajectoryRecord)
        if len(source.records) != expected:
            raise ValueError("Unexpected trajectory count")
        progress("正在调用裁判")
        # Allow one rubric correction without multiplying transport retries. The
        # desktop request budget also applies to the correction request.
        await judge_benchmark(
            output,
            snapshot,
            models,
            resume=True,
            validation_attempts=2,
            citation_strategy="adaptive",
        )
        results = JsonlStore(output / "judged.jsonl", EvalResult)
        if source.records.keys() != results.records.keys():
            raise ValueError("Missing judgments")
        progress("正在生成报告")
        generate_reports(
            output,
            list(results.records.values()),
            {p.id: p.subject for p in snapshot.problems},
            defaults.max_turns,
            {"markdown", "html"},
        )
