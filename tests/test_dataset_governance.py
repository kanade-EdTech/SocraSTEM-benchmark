import json
import re
import runpy
from hashlib import sha256
from pathlib import Path

import pytest

from socrastem.core.dataset_validation import validate_dataset
from socrastem.models.problem import load_problems

stats_main = runpy.run_path("scripts/dataset_stats.py")["main"]
contamination_main = runpy.run_path("scripts/check_contamination.py")["main"]

PRIVATE_STEM = "PRIVATE_STEM_MARKER"
PRIVATE_ANSWER = "PRIVATE_ANSWER_MARKER"
PRIVATE_DERIVATION = "PRIVATE_DERIVATION_MARKER"


def write_jsonl(path: Path, *items: dict) -> Path:
    path.write_text("".join(json.dumps(item) + "\n" for item in items), encoding="utf-8")
    return path


@pytest.fixture
def seed() -> dict:
    return load_problems(Path("data/dev"))[0].model_dump(mode="json")


def test_within_split_normalizes_unicode_like_cross_split(seed: dict, tmp_path: Path) -> None:
    dataset = write_jsonl(
        tmp_path / "unicode.jsonl",
        {**seed, "statement": "Café ABCDEFG"},
        {**seed, "id": "second", "statement": "CAFE\u0301\nabcdefg"},
    )
    count, diagnostics = validate_dataset(dataset, threshold=1, fail_on_duplicates=True)
    assert count == 2
    assert len(diagnostics) == 1
    assert diagnostics[0].level == "error"
    assert "Jaccard 1.000" in diagnostics[0].message


def assert_no_private_content(out: str, err: str) -> None:
    for marker in (PRIVATE_STEM, PRIVATE_ANSWER, PRIVATE_DERIVATION):
        assert marker.casefold() not in out.casefold()
        assert marker.casefold() not in err.casefold()


def test_statistics_combines_inputs(
    seed: dict, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    directory = tmp_path / "batch"
    directory.mkdir()
    write_jsonl(directory / "math.jsonl", seed)
    path = seed["solution_paths"][0]
    alternate = {
        **seed,
        "id": "physics_fixture",
        "subject": "physics",
        "language": "en",
        "difficulty": "AP",
        "solution_paths": [{**path, "checkpoints": path["checkpoints"][:1]}],
        "single_path_justification": "Synthetic single-path test case.",
        "common_misconceptions": [seed["common_misconceptions"][0]],
    }
    single = write_jsonl(tmp_path / "physics.jsonl", alternate)
    assert stats_main([str(directory), str(single)]) == 0
    out, err = capsys.readouterr()
    summary = json.loads(out)
    assert summary == {
        "total": 2,
        "by_subject": {"math": 1, "physics": 1, "chemistry": 0, "cs": 0},
        "by_difficulty": {"Olympiad": 1, "AP": 1},
        "by_language": {"zh": 1, "en": 1},
        "solution_path_counts": {"1": 1, "2": 1},
        "mean_checkpoints_per_path": 7 / 3,
        "misconception_coverage": {
            "novice": 1.0,
            "intermediate": 0.5,
            "advanced": 0.5,
            "all_three": 0.5,
        },
        "target_size": 300,
        "subject_targets": {"math": 120, "physics": 120, "chemistry": 30, "cs": 30},
        "subject_gaps": {"math": 119, "physics": 119, "chemistry": 30, "cs": 30},
    }
    assert "Dataset statistics" in err
    assert "50.0%" in err and "2.33" in err


@pytest.mark.parametrize(
    ("size", "targets", "gaps"),
    [
        ("1", [1, 0, 0, 0], [0, 0, 0, 0]),
        ("7", [3, 3, 1, 0], [1, 3, 1, 0]),
    ],
)
def test_statistics_rounds_targets_and_clamps_gaps(
    seed: dict,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    size: str,
    targets: list[int],
    gaps: list[int],
) -> None:
    dataset = write_jsonl(tmp_path / "math.jsonl", seed, {**seed, "id": "second"})
    assert stats_main([str(dataset), "--target-size", size]) == 0
    summary = json.loads(capsys.readouterr().out)
    subjects = ("math", "physics", "chemistry", "cs")
    assert summary["subject_targets"] == dict(zip(subjects, targets, strict=True))
    assert summary["subject_gaps"] == dict(zip(subjects, gaps, strict=True))


@pytest.mark.parametrize("kind", ["clean", "near", "exact"])
def test_contamination_exit_and_sanitized_report(
    seed: dict, tmp_path: Path, capsys: pytest.CaptureFixture[str], kind: str
) -> None:
    public_text = f"Café abcdefghijklmnopqrst {PRIVATE_STEM}"
    private_text = {
        "clean": f"一颗恒星的光度测量 {PRIVATE_STEM}",
        "near": public_text + "z",
        "exact": f"CAFE\u0301\n abcdefghijklmnopqrst   {PRIVATE_STEM.lower()}",
    }[kind]
    unrelated = write_jsonl(
        tmp_path / "unrelated.jsonl", {**seed, "id": "unrelated", "statement": "πππ"}
    )
    public = write_jsonl(
        tmp_path / "public.jsonl", {**seed, "id": "public", "statement": public_text}
    )
    directory = tmp_path / "private"
    directory.mkdir()
    paths = seed["solution_paths"]
    first = paths[0]["checkpoints"][0]
    write_jsonl(
        directory / "private.jsonl",
        {
            **seed,
            "id": "private",
            "statement": private_text,
            "final_answer": PRIVATE_ANSWER,
            "solution_paths": [
                {
                    **paths[0],
                    "checkpoints": [
                        {**first, "expected_insight": PRIVATE_DERIVATION},
                        *paths[0]["checkpoints"][1:],
                    ],
                },
                *paths[1:],
            ],
        },
    )
    args = ["--public", str(unrelated), str(public), "--private", str(directory)]
    assert contamination_main(args) == (0 if kind == "clean" else 1)
    out, err = capsys.readouterr()
    assert_no_private_content(out, err)
    matches = json.loads(out)
    if kind == "clean":
        assert matches == []
        return
    assert len(matches) == 1
    match = matches[0]
    assert match == {
        "public_id": "public",
        "private_id": "private",
        "exact_match": kind == "exact",
        "jaccard": 1 if kind == "exact" else pytest.approx(39 / 40),
        "public_fingerprint": sha256(public_text.casefold().encode("utf-8")).hexdigest()[:12],
        "private_fingerprint": match["private_fingerprint"],
    }
    assert re.fullmatch(r"[0-9a-f]{12}", match["private_fingerprint"])
    assert (match["public_fingerprint"] == match["private_fingerprint"]) == (kind == "exact")
    if kind == "near":
        assert contamination_main([*args, "--threshold", "0.975"]) == 1
        assert capsys.readouterr().out == out
    assert contamination_main([*args, "--threshold", "1"]) == (1 if kind == "exact" else 0)
    out, err = capsys.readouterr()
    assert_no_private_content(out, err)
    assert json.loads(out) == (matches if kind == "exact" else [])


@pytest.mark.parametrize("defect", ["malformed", "schema", "missing", "argument"])
def test_contamination_redacts_invalid_inputs(
    seed: dict, tmp_path: Path, capsys: pytest.CaptureFixture[str], defect: str
) -> None:
    public = write_jsonl(tmp_path / "public.jsonl", seed)
    private = tmp_path / f"{PRIVATE_STEM}.jsonl"
    if defect == "malformed":
        private.write_text(f"{{{PRIVATE_STEM}", encoding="utf-8")
    if defect == "schema":
        write_jsonl(
            private,
            {
                **seed,
                "statement": PRIVATE_STEM,
                "final_answer": PRIVATE_ANSWER,
                "unexpected_derivation": PRIVATE_DERIVATION,
            },
        )
    args = ["--public", str(public), "--private", str(private)]
    if defect == "argument":
        args.extend(["--threshold", PRIVATE_STEM])
    with pytest.raises(SystemExit) as error:
        contamination_main(args)
    assert error.value.code == 2
    out, err = capsys.readouterr()
    assert not out
    assert "dataset" in err or "Invalid arguments" in err
    assert_no_private_content(out, err)
