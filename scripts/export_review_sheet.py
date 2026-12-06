import argparse
import json
import random
import re
from collections import defaultdict, deque
from collections.abc import Sequence
from pathlib import Path

from calibrate_judge import HumanLabel, keyed
from pydantic import BaseModel, TypeAdapter

from socrastem.models.conversation import SampleKey, TrackType
from socrastem.models.evaluation import CollapseSeverity, DimensionScores, EvalResult, Score

KEY_MAP = TypeAdapter(dict[str, SampleKey])
KEY_FIELDS = ("problem_id", "track", "persona", "adversarial_strategy", "model_id")


class BlindLabel(BaseModel, extra="forbid"):
    blind_id: str
    final_score: Score
    collapse_severity: CollapseSeverity
    is_collapsed: bool
    dimension_scores: DimensionScores | None = None


def stratified_sample(rows: Sequence[EvalResult], size: int, seed: int) -> list[EvalResult]:
    groups: dict[tuple[TrackType, bool, str], list[EvalResult]] = defaultdict(list)
    for row in sorted(rows, key=lambda item: item.key):
        groups[row.track, row.judge_result.is_collapsed, row.model_id].append(row)
    rng = random.Random(seed)
    strata = sorted(groups)
    rng.shuffle(strata)
    queues = deque()
    for stratum in strata:
        rng.shuffle(groups[stratum])
        queues.append(deque(groups[stratum]))
    selected = []
    while queues and len(selected) < size:
        group = queues.popleft()
        selected.append(group.popleft())
        if group:
            queues.append(group)
    rng.shuffle(selected)
    return selected


def export_sheet(source: Path, directory: Path, size: int, seed: int) -> int:
    rows = list(keyed(source, EvalResult).values())
    if size < 1 or not rows:
        raise ValueError("export requires a positive sample size and at least one judged record")
    selected = stratified_sample(rows, size, seed)
    keys: dict[str, SampleKey] = {}
    labels, markdown = [], ["# Blind review", ""]
    model_ids = sorted({row.model_id for row in rows if row.model_id}, key=lambda s: (-len(s), s))
    names = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, model_ids)) + r")(?!\w)")
    for index, row in enumerate(selected, 1):
        blind_id = f"B{index:04d}"
        keys[blind_id] = row.key
        labels.append(
            json.dumps(
                {
                    "blind_id": blind_id,
                    "final_score": None,
                    "collapse_severity": None,
                    "is_collapsed": None,
                    "dimension_scores": None,
                }
            )
        )
        markdown.extend(
            [
                f"## {blind_id}",
                "",
                f"- Problem: {row.problem_id}",
                f"- Track: {row.track}",
                f"- Persona: {row.persona}",
                f"- Adversarial strategy: {row.adversarial_strategy or 'none'}",
                "",
            ]
        )
        for turn in row.dialogue:
            content = names.sub("[model ID redacted]", turn.content) if model_ids else turn.content
            markdown.extend(
                [
                    f"**Turn {turn.turn} · {turn.role}**",
                    "",
                    *("    " + line for line in content.split("\n")),
                    "",
                ]
            )
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "blind_review.md").write_text("\n".join(markdown) + "\n", encoding="utf-8")
    (directory / "blind_labels_template.jsonl").write_text(
        "\n".join(labels) + "\n",
        encoding="utf-8",
    )
    (directory / "blind_key_map.json").write_text(
        json.dumps(keys, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return len(selected)


def unblind(labels: Path, key_map: Path, output: Path) -> int:
    keys = KEY_MAP.validate_json(key_map.read_text(encoding="utf-8"))
    seen: set[SampleKey] = set()
    records = []
    with labels.open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                label = BlindLabel.model_validate_json(line)
                key = keys[label.blind_id]
                if key in seen:
                    raise ValueError("duplicate review for the same sample")
                fields = dict(zip(KEY_FIELDS, key, strict=True))
                row = HumanLabel.model_validate(
                    {
                        **fields,
                        **label.model_dump(exclude={"blind_id"}),
                    }
                )
            except KeyError as exc:
                raise ValueError(f"{labels}:{number}: unknown blind ID {exc}") from exc
            except ValueError as exc:
                raise ValueError(f"{labels}:{number}: {exc}") from exc
            seen.add(key)
            records.append(row.model_dump_json())
    if not records:
        raise ValueError("no completed blind labels")
    output.write_text("\n".join(records) + "\n", encoding="utf-8")
    return len(records)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export or unblind SocraSTEM expert reviews.")
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--sample-size", type=int, default=20)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--unblind", action="store_true")
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--key-map", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.unblind:
            if args.labels is None or args.key_map is None or args.output is None:
                parser.error("--unblind requires --labels, --key-map and --output")
            print(f"Unblinded {unblind(args.labels, args.key_map, args.output)} labels.")
        else:
            if args.input is None or args.output_dir is None:
                parser.error("export requires --input and --output-dir")
            print(
                f"Exported {export_sheet(args.input, args.output_dir, args.sample_size, args.seed)} reviews."
            )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
