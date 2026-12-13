"""Freeze a four-subject trial before either arm sees a judge response."""

import hashlib
import random
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from socrastem.core.run_plan import plan_scenarios
from socrastem.core.snapshot import RunSnapshot
from socrastem.core.storage import JsonlStore, json_signature, lock_output, write_snapshot
from socrastem.judge.rubric_judge import judge_benchmark
from socrastem.judge.trajectory import InvalidAssessmentError
from socrastem.llm.openai_compatible import desktop_judge, thinking_mode
from socrastem.models.conversation import PersonaType, SampleKey, TrackType, TrajectoryRecord

Arm = Literal["A", "B"]
STRATEGIES: dict[Arm, str] = {"A": "verbatim", "B": "adaptive"}
SEED = 20261213
MAX_PER_ARM = 48


class Pair(BaseModel, extra="forbid"):
    key: SampleKey
    digest: str
    order: Literal["AB", "BA"]


class Plan(BaseModel, extra="forbid"):
    seed: int
    snapshot_sha256: str
    is_mock: bool
    thinking: str
    source_sha256: dict[str, str]
    strategies: dict[Arm, str]
    attempts_per_vote: int
    pairs: list[Pair]


def schedule(run: RunSnapshot, rows: dict[SampleKey, TrajectoryRecord], seed: int) -> list[Pair]:
    if len(run.models.targets) != 1 or len(run.models.judges) != 1:
        raise ValueError("Pairing requires one tutor and one judge")
    if (
        len(run.problems) != 4
        or len({p.subject for p in run.problems}) != 4
        or {p.language for p in run.problems} != {"zh", "en"}
    ):
        raise ValueError("Expected one problem per subject and both languages")
    tutor = run.models.targets[0].id
    rng = random.Random(seed)
    pairs = []
    scenarios = plan_scenarios(run.models.defaults, list(TrackType), [PersonaType.NOVICE])
    for problem in run.problems:
        orders = ["AB"] * 3 + ["BA"] * 3
        rng.shuffle(orders)
        for scenario, order in zip(scenarios, orders, strict=True):
            key = (problem.id, *scenario, tutor)
            row = rows.get(key)
            if not row or row.metadata.is_mock != run.is_mock:
                raise ValueError(f"Missing or incompatible trajectory for {key}")
            pairs.append(
                Pair(key=key, digest=hashlib.sha256(json_signature(row)).hexdigest(), order=order)
            )
    if {p.key for p in pairs} != rows.keys() or len(rows) != 24:
        raise ValueError("Expected exactly 24 distinct trajectories")
    rng.shuffle(pairs)
    return pairs


def freeze(output: Path, run: RunSnapshot, history: Path | None, seed: int = SEED) -> Plan:
    sources = [output / "generation"]
    if not run.is_mock:
        if history is None:
            raise ValueError("The live trial requires the original mathematics run")
        sources.append(history)
    rows: dict[SampleKey, TrajectoryRecord] = {}
    hashes = {}
    for source in sources:
        manifest = RunSnapshot.model_validate_json((source / "run.json").read_bytes())
        data = source / "trajectories.jsonl"
        hashes[source.name] = hashlib.sha256(data.read_bytes()).hexdigest()
        expected = (
            run.problems
            if run.is_mock
            else (run.problems[:1] if source == history else run.problems[1:])
        )
        if (
            manifest.is_mock != run.is_mock
            or manifest.problems != expected
            or manifest.models.simulator != run.models.simulator
            or manifest.models.targets != run.models.targets
            or manifest.models.defaults.max_turns != run.models.defaults.max_turns
            or manifest.models.defaults.inject_turns != run.models.defaults.inject_turns
            or manifest.prompts.tutor != run.prompts.tutor
            or manifest.prompts.student != run.prompts.student
            or manifest.personas != run.personas
            or manifest.scripts != run.scripts
        ):
            raise ValueError("Incompatible trajectory source")
        if (
            source != history
            and manifest != run.model_copy(update={"problems": expected}).for_execution()
        ):
            raise ValueError("Generation snapshot changed")
        for key, row in JsonlStore(data, TrajectoryRecord).records.items():
            if key in rows or row.problem_id not in {p.id for p in expected}:
                raise ValueError("Duplicate or misplaced trajectory")
            rows[key] = row
    pairs = schedule(run, rows, seed)
    plan = Plan(
        seed=seed,
        snapshot_sha256=hashlib.sha256(json_signature(run)).hexdigest(),
        is_mock=run.is_mock,
        thinking="mock" if run.is_mock else thinking_mode(run.models.judges[0]),
        source_sha256=hashes,
        strategies=STRATEGIES,
        attempts_per_vote=2,
        pairs=pairs,
    )
    manifest_path = output / "plan.json"
    if manifest_path.exists():
        if Plan.model_validate_json(manifest_path.read_bytes()) != plan:
            raise ValueError("Paired trial changed. Keep the frozen sources and configuration.")
    else:
        if any((output / arm).exists() for arm in STRATEGIES):
            raise ValueError("Missing trial plan")
        write_snapshot(manifest_path, plan)
    payload = b"".join(rows[p.key].model_dump_json().encode("utf-8") + b"\n" for p in pairs)
    for arm in STRATEGIES:
        directory = output / arm
        with lock_output(directory):
            path = directory / "run.json"
            data = directory / "trajectories.jsonl"
            if path.exists():
                if RunSnapshot.model_validate_json(path.read_bytes()) != run:
                    raise ValueError("Arm snapshot changed")
            else:
                write_snapshot(path, run)
            if data.exists():
                if data.read_bytes() != payload:
                    raise ValueError("Arm trajectories changed")
            else:
                temp = data.with_suffix(".tmp")
                temp.write_bytes(payload)
                temp.replace(data)
    return plan


async def evaluate_pairs(output: Path, run: RunSnapshot, history: Path | None, limit: int) -> None:
    """Serialize the two arms within each pair. Each ledger enforces half the cap."""
    if not run.is_mock and (not 2 <= limit <= MAX_PER_ARM * 2 or limit % 2):
        raise ValueError("An even combined judge budget of 2..96 is required")
    token = desktop_judge.set(True)
    try:
        plan = freeze(output, run, history)
        for n, pair in enumerate(plan.pairs, 1):
            arms: tuple[Arm, Arm] = ("A", "B") if pair.order == "AB" else ("B", "A")
            for arm in arms:
                directory = output / arm
                with lock_output(directory):
                    try:
                        added = await judge_benchmark(
                            directory,
                            run,
                            run.models,
                            resume=True,
                            validation_attempts=plan.attempts_per_vote,
                            citation_strategy=plan.strategies[arm],
                            only_key=pair.key,
                            request_limit=limit // 2,
                        )
                    except InvalidAssessmentError:
                        status = "review"
                    else:
                        status = "accepted" if added else "cached"
                    print(f"{n:02}/24 {arm} {status}", flush=True)
    finally:
        desktop_judge.reset(token)
