import importlib.util
import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest
import yaml


@pytest.mark.parametrize(
    ("explicit", "cleanup", "preexisting", "report_fails", "removed"),
    [
        (False, False, False, False, False),
        (False, True, False, False, True),
        (True, True, False, False, True),
        (True, True, True, False, False),
        (True, True, False, True, False),
    ],
)
def test_verify_output_and_cleanup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    explicit: bool,
    cleanup: bool,
    preexisting: bool,
    report_fails: bool,
    removed: bool,
) -> None:
    spec = importlib.util.spec_from_file_location("verify_offline", "scripts/verify_offline.py")
    assert spec is not None and spec.loader is not None
    verify = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(verify)
    monkeypatch.setattr(verify, "ROOT", tmp_path)
    monkeypatch.chdir(tmp_path)
    custom_output = tmp_path / "custom output" / "mock"
    if preexisting:
        custom_output.mkdir(parents=True)
        (custom_output / "keep.txt").touch()
    checks: list[tuple[str, ...]] = []
    stage_calls: list[tuple[str, Path]] = []

    def fake_run(
        command: Sequence[str], *, cwd: Path, check: bool
    ) -> subprocess.CompletedProcess[str]:
        assert cwd == tmp_path
        if command[1] != "-c":
            checks.append(tuple(command[1:]))
        if command[1:3] == ["-m", "socrastem.cli"] and command[3] in {"run", "judge", "report"}:
            stage = command[3]
            flag = "--output" if stage == "run" else "--input"
            directory = Path(command[command.index(flag) + 1])
            assert directory.is_dir()
            stage_calls.append((stage, directory))
            if stage == "report" and report_fails:
                assert check
                raise subprocess.CalledProcessError(9, command)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    argv = ["--output", str(custom_output.relative_to(tmp_path))] if explicit else []
    if cleanup:
        argv.append("--cleanup")
    assert verify.main(argv) == (9 if report_fails else 0)
    assert checks[:3] == [
        ("scripts/validate_dataset.py", "data/dev", "--fail-on-duplicates"),
        ("-m", "socrastem.cli", "validate", "data/dev", "--fail-on-duplicates"),
        ("-m", "ruff", "check", "src", "tests", "scripts"),
    ]
    assert checks[3][:4] == ("-m", "pytest", "--cov=socrastem", "--cov-report=term-missing")
    assert len(checks) == 7
    output = stage_calls[0][1]
    assert stage_calls == [(stage, output) for stage in ("run", "judge", "report")]
    if explicit:
        assert output == custom_output
    else:
        assert output.parent == tmp_path / "runs"
        assert output.name.startswith("verify_mock_")
    assert output.exists() is not removed
    if preexisting:
        assert (output / "keep.txt").exists()


def test_ci_workflow_yaml_matrix_and_commands() -> None:
    workflow = yaml.safe_load(Path(".github/workflows/ci.yml").read_text(encoding="utf-8"))
    assert set(workflow["on"]) == {"push", "pull_request"}
    job = workflow["jobs"]["verify"]
    assert job["runs-on"] == "ubuntu-latest"
    assert job["strategy"]["matrix"]["python-version"] == ["3.11", "3.12"]
    assert [step["run"] for step in job["steps"] if "run" in step] == [
        'pip install -e ".[dev]"',
        "python scripts/verify_offline.py --cleanup",
    ]
