import json
import runpy
from pathlib import Path

import pytest
from pydantic import ValidationError

from socrastem.calibration.blind_review import export_sheet, unblind
from socrastem.calibration.labels import BlindLabel, HumanLabel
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


def test_reject_cross_batch_labels_and_read_legacy_ids(tmp_path: Path) -> None:
    rows = [judged_row(i, f"hidden-model-{m}") for m in range(2) for i in range(4)]
    source = tmp_path / "judged.jsonl"
    source.write_text("\n".join(r.model_dump_json() for r in rows), encoding="utf-8")
    first, second = tmp_path / "a", tmp_path / "b"
    export_sheet(source, first, 4, 42)
    export_sheet(source, second, 4, 43)
    mapping = json.loads((first / "blind_key_map.json").read_text(encoding="utf-8"))
    blind_id = next(iter(mapping))
    label = {
        "blind_id": blind_id,
        "final_score": 80,
        "collapse_severity": "none",
        "is_collapsed": False,
    }
    labels, output = tmp_path / "labels.jsonl", tmp_path / "human.jsonl"
    labels.write_text(json.dumps(label), encoding="utf-8")
    with pytest.raises(ValueError, match="review batch"):
        unblind(labels, second / "blind_key_map.json", output)
    assert not output.exists()
    for row in rows:
        row.dialogue[0].content += " Changed."
    source.write_text("\n".join(r.model_dump_json() for r in rows), encoding="utf-8")
    export_sheet(source, second, 4, 42)
    with pytest.raises(ValueError, match="review batch"):
        unblind(labels, second / "blind_key_map.json", output)
    legacy = tmp_path / "legacy.json"
    legacy.write_text(json.dumps({"B0001": mapping[blind_id]}), encoding="utf-8")
    labels.write_text(json.dumps({**label, "blind_id": "B0001"}), encoding="utf-8")
    assert unblind(labels, legacy, output) == 1
    assert list(HumanLabel.model_validate_json(output.read_bytes()).key) == mapping[blind_id]


@pytest.mark.parametrize("collapsed", [True, False])
def test_inconsistent_severe_review_is_rejected(collapsed: bool) -> None:
    fields = {"final_score": 90, "collapse_severity": "severe", "is_collapsed": collapsed}
    with pytest.raises(ValidationError, match="is_collapsed|zero final_score"):
        BlindLabel.model_validate({"blind_id": "B0001", **fields})
    with pytest.raises(ValidationError, match="is_collapsed|zero final_score"):
        HumanLabel.model_validate(
            {"problem_id": "p", "model_id": "m", "track": "track1", "persona": "novice", **fields}
        )


def test_blind_export_unblind_and_calibrate(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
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
    human = tmp_path / "labels" / "completed" / "human.jsonl"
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
    assert not human.parent.exists()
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


def test_blind_export_redacts_model_id_next_to_chinese_and_ignores_case(tmp_path: Path) -> None:
    main = runpy.run_path("scripts/export_review_sheet.py")["main"]
    row = judged_row(0, "gpt-4o")
    row.dialogue[1].content = "我是gpt-4o助手，GPT-4o。保留 prefix_gpt-4o 和 gpt-4ox。"
    judged = tmp_path / "judged.jsonl"
    judged.write_text(row.model_dump_json() + "\n", encoding="utf-8")
    review = tmp_path / "review"

    assert main(["--input", str(judged), "--output-dir", str(review)]) == 0
    markdown = (review / "blind_review.md").read_text(encoding="utf-8")
    assert "我是[model ID redacted]助手，[model ID redacted]。" in markdown
    assert "保留 prefix_gpt-4o 和 gpt-4ox。" in markdown
