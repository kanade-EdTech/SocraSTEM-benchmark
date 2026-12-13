import json
import random
import re
from collections import defaultdict, deque
from collections.abc import Sequence
from hashlib import sha256
from pathlib import Path

from pydantic import TypeAdapter

from socrastem.calibration.labels import BlindLabel, HumanLabel, keyed
from socrastem.models.conversation import SampleKey, TrackType
from socrastem.models.evaluation import EvalResult

KEY_MAP = TypeAdapter(dict[str, SampleKey])
KEY_FIELDS = ("problem_id", "track", "persona", "adversarial_strategy", "model_id")


def _batch_digest(selected: Sequence[EvalResult]) -> str:
    """Bind review IDs to the ordered assignment and the actual transcript."""
    digest = sha256()
    for row in selected:
        turns = [(t.turn, t.role, t.content) for t in row.dialogue]
        digest.update(json.dumps([row.run_id, row.key, turns]).encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()[:16]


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
    batch = _batch_digest(selected)
    keys: dict[str, SampleKey] = {}
    labels, markdown = [], ["# Blind review", ""]
    model_ids = sorted({row.model_id for row in rows if row.model_id}, key=lambda s: (-len(s), s))
    names = re.compile(
        r"(?<![A-Za-z0-9_])(?:" + "|".join(map(re.escape, model_ids)) + r")(?![A-Za-z0-9_])",
        re.IGNORECASE | re.ASCII,
    )
    for index, row in enumerate(selected, 1):
        blind_id = f"B{index:04d}-{batch}"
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
                raise ValueError(
                    f"{labels}:{number}: unknown blind ID {exc}, check the review batch"
                ) from exc
            except ValueError as exc:
                raise ValueError(f"{labels}:{number}: {exc}") from exc
            seen.add(key)
            records.append(row.model_dump_json())
    if not records:
        raise ValueError("no completed blind labels")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(records) + "\n", encoding="utf-8")
    return len(records)
