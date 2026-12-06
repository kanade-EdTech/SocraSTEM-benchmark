import argparse
import json
from pathlib import Path

from socrastem.core.dataset_validation import validate_dataset, validation_json


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate SocraSTEM JSON/JSONL datasets.")
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--threshold", type=float, default=0.85)
    parser.add_argument("--fail-on-duplicates", action="store_true")
    args = parser.parse_args()
    schema_file = Path(__file__).resolve().parents[1] / "data/schemas/problem.schema.json"
    schema = json.loads(schema_file.read_text(encoding="utf-8"))
    try:
        count, diagnostics = validate_dataset(
            args.dataset,
            threshold=args.threshold,
            fail_on_duplicates=args.fail_on_duplicates,
            schema=schema,
        )
    except ValueError as exc:
        parser.error(str(exc))
    print(validation_json(count, diagnostics))
    return int(any(item.level == "error" for item in diagnostics))


if __name__ == "__main__":
    raise SystemExit(main())
