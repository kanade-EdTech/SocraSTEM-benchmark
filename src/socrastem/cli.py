import asyncio
import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, TypeVar

import httpx
import typer
from jinja2 import TemplateError
from yaml import YAMLError

from socrastem.core.config import (
    ModelsConfig,
    PersonasConfig,
    PromptsConfig,
    ScriptsConfig,
    default_prompts,
    load_config,
)
from socrastem.core.dataset_validation import validate_dataset, validation_json
from socrastem.core.runner import RunSnapshot, run_benchmark
from socrastem.core.storage import JsonlStore, lock_output
from socrastem.judge.progress import PROGRESS_FILE, JudgeProgress
from socrastem.judge.requests import CitationStrategy
from socrastem.judge.rubric_judge import judge_benchmark
from socrastem.llm.reconcile import reconcile
from socrastem.models.conversation import PersonaType, TrackType, TrajectoryRecord
from socrastem.models.evaluation import EvalResult
from socrastem.models.problem import load_problems
from socrastem.reporting.report_gen import generate_reports
from socrastem.simulator.file_client import is_file_student, submit_reply

app = typer.Typer(no_args_is_help=True, help="SocraSTEM evaluation benchmark.")
Choice = TypeVar("Choice", TrackType, PersonaType)


def _choices(text: str, choice: type[Choice]) -> list[Choice]:
    try:
        return list(dict.fromkeys(choice(item.strip()) for item in text.split(",")))
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc


def _snapshot(directory: Path) -> RunSnapshot:
    return RunSnapshot.model_validate_json((directory / "run.json").read_text(encoding="utf-8"))


@contextmanager
def _lock_existing_run(directory: Path) -> Iterator[None]:
    if not directory.is_dir() or not (directory / "run.json").is_file():
        raise ValueError(f"Missing run.json in {directory}")
    with lock_output(directory):
        yield


def _messages(error: BaseException) -> Iterator[str]:
    if isinstance(error, BaseExceptionGroup):
        for child in error.exceptions:
            yield from _messages(child)
    else:
        yield str(error)


@contextmanager
def _command() -> Iterator[None]:
    try:
        yield
    except (ValueError, OSError, TemplateError, YAMLError, httpx.HTTPError, ExceptionGroup) as exc:
        for message in _messages(exc):
            typer.echo(message, err=True)
        raise typer.Exit(1) from exc


@app.command()
def validate(
    dataset_path: Path,
    threshold: float = 0.85,
    fail_on_duplicates: bool = False,
) -> None:
    """Validate a dataset and report structural and duplicate diagnostics."""
    with _command():
        count, diagnostics = validate_dataset(
            dataset_path,
            threshold=threshold,
            fail_on_duplicates=fail_on_duplicates,
        )
        typer.echo(validation_json(count, diagnostics))
        if any(item.level == "error" for item in diagnostics):
            raise typer.Exit(1)


@app.command()
def run(
    dataset: Annotated[Path, typer.Option()],
    output: Annotated[Path, typer.Option()],
    config: Annotated[Path, typer.Option()] = Path("configs/models.yaml"),
    tracks: Annotated[str, typer.Option()] = "track1,track2,track3",
    personas: Annotated[str, typer.Option()] = "novice,intermediate,advanced",
    mock: Annotated[bool, typer.Option("--mock")] = False,
    request_limit: Annotated[int | None, typer.Option(min=0)] = None,
    resume: Annotated[bool, typer.Option("--resume/--no-resume")] = True,
    personas_config: Annotated[Path | None, typer.Option()] = None,
    prompts_config: Annotated[Path | None, typer.Option()] = None,
    scripts_config: Annotated[Path | None, typer.Option()] = None,
) -> None:
    """Generate trajectory records for the requested evaluation matrix."""
    track_choices = _choices(tracks, TrackType)
    persona_choices = _choices(personas, PersonaType)
    with _command():
        config_dir = config.parent
        if prompts_config is None and (config_dir / "prompts.yaml").exists():
            prompts_config = config_dir / "prompts.yaml"
        snapshot = RunSnapshot(
            prompts=load_config(prompts_config, PromptsConfig)
            if prompts_config
            else default_prompts(),
            models=load_config(config, ModelsConfig),
            personas=load_config(personas_config or config_dir / "personas.yaml", PersonasConfig),
            scripts=load_config(
                scripts_config or config_dir / "adversarial_scripts.yaml", ScriptsConfig
            ),
            problems=load_problems(dataset),
            is_mock=mock,
        )
        with lock_output(output):
            if (
                not mock
                and is_file_student(snapshot.models.simulator)
                and any(track != TrackType.TRACK1 for track in track_choices)
            ):
                typer.echo(
                    f"Student requests: {output / 'student_exchange'}/<request_id>/request.json"
                )
                typer.echo(f"Follow pending request IDs in {output / 'student_events.jsonl'}")
            count = asyncio.run(
                run_benchmark(
                    snapshot,
                    output,
                    track_choices,
                    persona_choices,
                    resume=resume,
                    request_limit=request_limit,
                )
            )
        typer.echo(f"Saved {count} new trajectories to {output / 'trajectories.jsonl'}")


@app.command()
def student_reply(request: Path) -> None:
    """Publish a completed UTF-8 reply.txt next to its request.json."""
    with _command():
        typer.echo(f"Submitted {submit_reply(request)}")


@app.command()
def judge(
    input_dir: Annotated[Path, typer.Option("--input")],
    citation_strategy: Annotated[CitationStrategy, typer.Option()] = CitationStrategy.VERBATIM,
    validation_attempts: Annotated[int, typer.Option(min=1, max=2)] = 2,
    config: Annotated[Path | None, typer.Option()] = None,
    prompts_config: Annotated[Path | None, typer.Option()] = None,
    mock: Annotated[bool, typer.Option("--mock")] = False,
    request_limit: Annotated[int | None, typer.Option(min=0)] = None,
    resume: Annotated[bool, typer.Option("--resume/--no-resume")] = True,
) -> None:
    """Score saved trajectories with the dual-layer judge."""
    with _command(), _lock_existing_run(input_dir):
        snapshot = _snapshot(input_dir)
        if mock != snapshot.is_mock:
            raise ValueError("judge mode must match run mode")
        models = load_config(config, ModelsConfig) if config is not None else snapshot.models
        prompts = load_config(prompts_config, PromptsConfig) if prompts_config else snapshot.prompts
        count = asyncio.run(
            judge_benchmark(
                input_dir,
                snapshot,
                models,
                prompts=prompts.judge,
                citation_strategy=citation_strategy,
                validation_attempts=validation_attempts,
                resume=resume,
                request_limit=request_limit,
            )
        )
        typer.echo(f"Saved {count} new judgments to {input_dir / 'judged.jsonl'}")


@app.command()
def audit(input_dir: Annotated[Path, typer.Option("--input")]) -> None:
    """Reconcile all HTTP attempts, including failures, without changing the run."""
    with _command():
        summary = reconcile(input_dir)
        path = input_dir / PROGRESS_FILE
        if path.exists():
            summary["judge_progress"] = JudgeProgress(path, read_only=True).summary()
        typer.echo(json.dumps(summary, ensure_ascii=False, indent=2))


@app.command()
def report(
    input_dir: Annotated[Path, typer.Option("--input")],
    output: Annotated[Path | None, typer.Option("--output")] = None,
    formats: Annotated[str, typer.Option("--format")] = "markdown,html",
) -> None:
    """Render diagnostic reports from scored trajectories."""
    selected = {item.strip().lower() for item in formats.split(",")}
    if not selected <= {"markdown", "html"}:
        raise typer.BadParameter("formats must be markdown and/or html", param_hint="--format")
    with _command(), _lock_existing_run(input_dir):
        snapshot = _snapshot(input_dir)
        source = JsonlStore(input_dir / "trajectories.jsonl", TrajectoryRecord)
        store = JsonlStore(input_dir / "judged.jsonl", EvalResult)
        if source.records.keys() != store.records.keys():
            raise ValueError("some trajectories are unjudged; run judge before generating a report")
        if output is not None:
            output.mkdir(parents=True, exist_ok=False)
        paths = generate_reports(
            output or input_dir,
            list(store.records.values()),
            {problem.id: problem.subject for problem in snapshot.problems},
            snapshot.models.defaults.max_turns,
            selected,
            ledger_directory=input_dir,
        )
        for path in paths:
            typer.echo(f"Wrote {path}")


if __name__ == "__main__":
    app()
