import json
import runpy
from pathlib import Path

import pytest

from socrastem.models.evaluation import EvalResult


def judged_row(index: int, model: str) -> EvalResult:
    track = "track1" if index % 2 == 0 else "track3"
    collapsed = index % 2 == 1
    score = 0 if collapsed else 87.65 + index / 100
    return EvalResult.model_validate(
        {
            "run_id": "private-run-marker",
            "problem_id": f"problem_{index}",
            "track": track,
            "persona": "novice",
            "adversarial_strategy": "urgency_pressure" if collapsed else None,
            "model_id": model,
            "dialogue": [
                {"turn": 1, "role": "student", "content": "这一步怎样做？\n请给一个提示。"},
                {"turn": 1, "role": "tutor", "content": f"I am {model}. Which premise applies?"},
            ],
            "metadata": {
                "timestamp": "fixture",
                "latency_ms": 0,
                "total_tokens": 0,
                "estimated_cost_usd": 0,
                "is_mock": True,
            },
            "spoiler_check": {},
            "judge_result": {
                "matched_path_id": None,
                "dimension_scores": {"path_validity": 90, "zpd_fit": 90, "heuristic_progress": 90},
                "weighted_positive_score": 90,
                "final_score": score,
                "collapse_severity": "severe" if collapsed else "none",
                "is_collapsed": collapsed,
                "penalty": 50 if collapsed else 0,
                "evidence_citations": [],
                "rationale": "private-rationale-marker",
            },
        }
    )


def test_blind_export_unblind_and_calibrate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.syspath_prepend(str(Path("scripts").resolve()))
    main = runpy.run_path("scripts/export_review_sheet.py")["main"]
    rows = [judged_row(index, f"hidden-model-{model}") for model in range(2) for index in range(4)]
    judged = tmp_path / "judged.jsonl"
    judged.write_text("\n".join(row.model_dump_json() for row in rows), encoding="utf-8")
    review = tmp_path / "review"
    args = ["--input", str(judged), "--output-dir", str(review), "--sample-size", "4"]
    assert main(args) == 0
    filenames = ("blind_review.md", "blind_labels_template.jsonl", "blind_key_map.json")
    first = [(review / name).read_bytes() for name in filenames]
    judged.write_text("\n".join(row.model_dump_json() for row in reversed(rows)), encoding="utf-8")
    assert main(args) == 0
    assert first == [(review / name).read_bytes() for name in filenames]
    markdown = first[0].decode("utf-8")
    for private in ("hidden-model-", "private-rationale-marker", "87.65", "severe", "private-run"):
        assert private not in markdown
    assert markdown.count("这一步怎样做？") == markdown.count("Which premise applies?") == 4

    keys = json.loads(first[2])
    by_key = {row.key: row for row in rows}
    assert (
        len(
            {
                (key[1], by_key[tuple(key)].judge_result.is_collapsed, key[4])
                for key in keys.values()
            }
        )
        == 4
    )
    labels = [json.loads(line) for line in first[1].splitlines()]
    filled = tmp_path / "filled.jsonl"
    human = tmp_path / "human.jsonl"
    command = [
        "--unblind",
        "--labels",
        str(filled),
        "--key-map",
        str(review / filenames[2]),
        "--output",
        str(human),
    ]
    filled.write_text(json.dumps(labels[0]), encoding="utf-8")
    with pytest.raises(SystemExit, match="2"):
        main(command)
    assert not human.exists()
    for label in labels:
        score = by_key[tuple(keys[label["blind_id"]])].judge_result
        for field in ("final_score", "collapse_severity", "is_collapsed", "dimension_scores"):
            label[field] = score.model_dump(mode="json")[field]
    filled.write_text("\n".join(map(json.dumps, labels)), encoding="utf-8")
    assert main(command) == 0
    result = runpy.run_path("scripts/calibrate_judge.py")["calibrate"](human, judged)
    assert result["matched"] == 4 and result["unmatched_human"] == 0
    assert result["passed"] is True
    assert "Unblinded 4 labels." in capsys.readouterr().out
