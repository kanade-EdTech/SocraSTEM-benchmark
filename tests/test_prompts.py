import json
from pathlib import Path

import pytest
import yaml
from jinja2 import UndefinedError
from pydantic import ValidationError
from typer.testing import CliRunner

from socrastem.cli import app
from socrastem.core.config import PersonasConfig, PromptsConfig, default_prompts, load_config
from socrastem.core.llm_client import MockLLMClient
from socrastem.models.conversation import PersonaType, TrackType
from socrastem.models.problem import load_problems
from socrastem.simulator.student_agent import StudentAgent, StudentProblemView


def test_distributed_templates_match_legacy_defaults() -> None:
    configured = load_config(Path("configs/prompts.yaml"), PromptsConfig)
    assert configured == default_prompts()
    raw = configured.model_dump()
    raw["student"]["unknown"] = "unexpected"
    with pytest.raises(ValidationError, match="extra_forbidden"):
        PromptsConfig.model_validate(raw)


@pytest.mark.parametrize(
    ("field", "variable"),
    [("system", "final_answer"), ("user_suffix", "solution_paths"), ("system", "problem")],
)
async def test_student_template_cannot_access_protected_data(field: str, variable: str) -> None:
    problem = load_problems(Path("data/dev"))[0]
    persona = PersonaType.NOVICE
    profile = load_config(Path("configs/personas.yaml"), PersonasConfig)
    agent = StudentAgent(
        MockLLMClient(),
        StudentProblemView.from_problem(problem, persona),
        persona,
        problem.language,
        profile.personas[persona][problem.language],
        TrackType.TRACK2,
    )
    setattr(agent.prompts, field, "{{ " + variable + " }}")
    with pytest.raises(UndefinedError, match=variable):
        await agent.respond([])


def test_cli_legacy_resume_and_prompt_drift(tmp_path: Path) -> None:
    runner = CliRunner()
    out = tmp_path / "run"
    dataset = tmp_path / "one.jsonl"
    dataset.write_text(load_problems(Path("data/dev"))[0].model_dump_json(), encoding="utf-8")
    run = [
        "run",
        "--dataset",
        str(dataset),
        "--output",
        str(out),
        "--mock",
        "--tracks",
        "track1",
        "--personas",
        "novice",
    ]
    judge = ["judge", "--input", str(out), "--mock"]
    assert runner.invoke(app, run).exit_code == 0
    assert runner.invoke(app, judge).exit_code == 0
    manifest = out / "run.json"
    legacy = json.loads(manifest.read_text(encoding="utf-8"))
    assert legacy.pop("prompts") == default_prompts().model_dump()
    manifest.write_text(json.dumps(legacy), encoding="utf-8")
    judge_manifest = out / "judge_config.json"
    saved = json.loads(judge_manifest.read_text(encoding="utf-8"))
    judge_manifest.write_text(json.dumps(saved["models"]), encoding="utf-8")
    assert "0 new trajectories" in runner.invoke(app, run).output
    assert "0 new judgments" in runner.invoke(app, judge).output

    config = default_prompts()
    config.judge.retry_correction = "Try a valid JSON response."
    custom = tmp_path / "templates.yaml"
    custom.write_text(yaml.safe_dump(config.model_dump()), encoding="utf-8")
    for command in (run, judge):
        result = runner.invoke(app, [*command, "--prompts-config", str(custom), "--resume"])
        assert result.exit_code == 1 and "changed" in result.output
    assert runner.invoke(app, [*run, "--prompts-config", str(custom), "--no-resume"]).exit_code == 0
    assert runner.invoke(app, judge).exit_code == 0
    assert (
        json.loads(judge_manifest.read_text(encoding="utf-8"))["prompts"]
        == config.judge.model_dump()
    )
