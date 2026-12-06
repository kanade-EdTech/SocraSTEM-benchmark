import json
from collections import Counter
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from socrastem.core.dataset_validation import latex_error, problem_schema, validate_dataset
from socrastem.models.conversation import PersonaType
from socrastem.models.evaluation import EvalResult
from socrastem.models.problem import load_problems


def test_seed_schema_matches_models() -> None:
    schemas = Path("data/schemas")
    schema = json.loads((schemas / "problem.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    assert schema == problem_schema()
    result_schema = json.loads((schemas / "eval_result.schema.json").read_text(encoding="utf-8"))
    assert result_schema == {
        **EvalResult.model_json_schema(),
        "$schema": "https://json-schema.org/draft/2020-12/schema",
    }
    problems = load_problems(Path("data/dev"))
    assert len(problems) == 20
    for subject in ("math", "physics"):
        subset = [item for item in problems if item.subject == subject]
        assert Counter(item.language for item in subset) == {"zh": 7, "en": 3}
        assert {item.difficulty for item in subset} == {"AP", "Olympiad", "Undergrad"}
    for item in problems:
        assert item.canary == "socrastem:v1:canary"
        assert len(item.solution_paths) >= 2
        assert all(len(path.checkpoints) >= 3 for path in item.solution_paths)
        assert {m.trigger_persona for m in item.common_misconceptions} == set(PersonaType)
    assert validate_dataset(Path("data/dev"), fail_on_duplicates=True) == (20, [])


@pytest.fixture
def payload() -> dict:
    return load_problems(Path("data/dev"))[0].model_dump(mode="json", exclude_none=True)


@pytest.mark.parametrize(
    ("defect", "message"),
    [
        ("canary", "canary"),
        ("latex", "LaTeX"),
        ("single_path", "single_path_justification"),
        ("duplicate", "duplicate id"),
        ("step_id", "duplicate checkpoint"),
    ],
)
def test_invalid_items(tmp_path: Path, payload: dict, defect: str, message: str) -> None:
    if defect == "canary":
        del payload["canary"]
    elif defect == "latex":
        payload["statement"] += "$z"
    elif defect == "single_path":
        payload["solution_paths"] = payload["solution_paths"][:1]
    elif defect == "step_id":
        steps = payload["solution_paths"][0]["checkpoints"]
        steps.append(steps[0])
    data = [payload, payload] if defect == "duplicate" else [payload]
    path = tmp_path / "mixed.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    count, diagnostics = validate_dataset(tmp_path)
    assert count == len(data)
    assert any(item.level == "error" and message in item.message for item in diagnostics)


def test_duplicate_warning_and_single_path_exception(tmp_path: Path, payload: dict) -> None:
    payload["solution_paths"] = payload["solution_paths"][:1]
    payload["single_path_justification"] = "Unique construction required by the problem."
    path = tmp_path / "items.jsonl"
    path.write_text(
        "\n".join(json.dumps(item) for item in (payload, {**payload, "id": "new"})),
        encoding="utf-8",
    )
    assert len(load_problems(path)) == 2
    assert validate_dataset(path)[1][0].level == "warning"
    assert validate_dataset(path, fail_on_duplicates=True)[1][0].level == "error"


@pytest.mark.parametrize(
    "text",
    [
        r"\] before opening",
        r"\begin{align}x\end{equation}",
        "display $$x$",
    ],
)
def test_delimiter_mismatch(text: str) -> None:
    assert latex_error(text)


def test_escaped_currency_and_nested_math() -> None:
    assert latex_error(r"\$5 and \(\frac{1}{2}\) and $$\begin{aligned}x\end{aligned}$$") is None


def test_empty_or_malformed(tmp_path: Path) -> None:
    assert validate_dataset(tmp_path)[1]
    file = tmp_path / "broken.jsonl"
    file.write_text("\n{oops}\n", encoding="utf-8")
    assert ":2" in validate_dataset(file)[1][0].message
    with pytest.raises(ValueError, match=":2"):
        load_problems(file)
