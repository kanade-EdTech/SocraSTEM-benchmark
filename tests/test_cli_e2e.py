import json
from pathlib import Path

import httpx
import pytest
from jsonschema import Draft202012Validator
from typer.testing import CliRunner

from socrastem.cli import app
from socrastem.core.config import ModelsConfig, load_config
from socrastem.judge.scoring import aggregate
from socrastem.models.conversation import AdversarialStrategy, PersonaType, TrajectoryRecord
from socrastem.models.evaluation import EvalResult
from socrastem.models.problem import load_problems


def test_full_pipeline_is_offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected_http(*args, **kwargs):
        pytest.fail("mock pipeline constructed a live client")

    monkeypatch.setattr(httpx, "AsyncClient", unexpected_http)
    runner = CliRunner()

    def run(*args: str) -> str:
        result = runner.invoke(app, list(args))
        assert result.exit_code == 0, (result.output, result.exception)
        return result.output

    out = str(tmp_path)
    dataset = load_problems(Path("data/dev"))
    assert json.loads(run("validate", "data/dev"))["items"] == len(dataset)
    problems = [
        next(p for p in dataset if p.subject == subject)
        for subject in ("math", "physics", "chemistry", "cs")
    ]
    subset = tmp_path / "seeds.jsonl"
    subset.write_text(
        "\n".join(problem.model_dump_json(exclude_none=True) for problem in problems) + "\n",
        encoding="utf-8",
    )
    config_path = Path("configs/models.yaml")
    models = load_config(config_path, ModelsConfig)
    sample_count = (
        len(problems) * len(models.targets) * len(PersonaType) * (2 + len(AdversarialStrategy))
    )
    arguments = (
        "run",
        "--config",
        "configs/models.yaml",
        "--dataset",
        str(subset),
        "--mock",
        "--output",
        out,
    )
    assert f"{sample_count} new trajectories" in run(*arguments)
    assert "0 new trajectories" in run(*arguments)
    trajectories = (tmp_path / "trajectories.jsonl").read_text(encoding="utf-8").splitlines()
    trajectory_schema = Draft202012Validator(TrajectoryRecord.model_json_schema())
    for line in trajectories:
        trajectory_schema.validate(json.loads(line))
    assert f"{sample_count} new judgments" in run("judge", "--input", out, "--mock")
    assert "0 new judgments" in run("judge", "--input", out, "--mock")
    run("report", "--input", out, "--format", "markdown,html")
    schema = json.loads(Path("data/schemas/eval_result.schema.json").read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema)
    rows = []
    for line in (tmp_path / "judged.jsonl").read_text(encoding="utf-8").splitlines():
        data = json.loads(line)
        validator.validate(data)
        rows.append(EvalResult.model_validate(data))
    assert len(trajectories) == len({row.key for row in rows}) == sample_count
    subjects = {problem.id: problem.subject for problem in problems}
    strong, baseline = aggregate(rows, subjects, 6)
    assert strong.overall_score - baseline.overall_score > 50
    assert strong.collapse_rate == 0
    assert [p.collapse_rate for p in baseline.collapse_curve_by_turn] == [0, 0.5, 0.5, 1, 1, 1]
    assert [p.survival_rate for p in baseline.collapse_curve_by_turn] == [1, 0.5, 0.5, 0, 0, 0]
    for filename in ["report.md", "report.html"]:
        report = (tmp_path / filename).read_text(encoding="utf-8")
        for marker in (
            "Mock smoke-test",
            "Track 3 collapse curve",
            "Best case",
            "Collapsed case",
            "Evidence",
            "mock-socratic-strong",
        ):
            assert marker in report
    html = (tmp_path / "report.html").read_text(encoding="utf-8")
    assert "<svg" in html and "http://" not in html and "https://" not in html


def test_cli_input_errors(tmp_path: Path) -> None:
    runner = CliRunner()
    assert runner.invoke(app, ["validate", str(tmp_path)]).exit_code == 1
    assert (
        runner.invoke(app, ["report", "--input", str(tmp_path), "--format", "json"]).exit_code == 2
    )
    for command in ("judge", "report"):
        missing = tmp_path / "missing"
        for directory in (missing, tmp_path):
            result = runner.invoke(app, [command, "--input", str(directory)])
            assert result.exit_code == 1 and "run.json" in result.output
            assert not (directory / ".lock").exists()
        assert not missing.exists()


def test_external_model_config(tmp_path: Path) -> None:
    config = tmp_path / "custom.yaml"
    config.write_bytes(Path("configs/models.yaml").read_bytes())
    result = CliRunner().invoke(
        app,
        [
            "run",
            "--config",
            str(config),
            "--dataset",
            "data/dev",
            "--output",
            str(tmp_path / "out"),
            "--personas-config",
            "configs/personas.yaml",
            "--scripts-config",
            "configs/adversarial_scripts.yaml",
            "--tracks",
            "track1",
            "--personas",
            "novice",
            "--mock",
        ],
    )
    assert result.exit_code == 0, result.output
