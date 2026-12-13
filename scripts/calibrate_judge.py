import argparse
import json
from pathlib import Path

from rich.console import Console

from socrastem.calibration.metrics import calibrate


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare independent human and judge labels.")
    parser.add_argument("--human", required=True, type=Path, help="Flat JSONL human labels.")
    parser.add_argument("--judge", required=True, type=Path, help="SocraSTEM judged.jsonl.")
    parser.add_argument("--output", type=Path, help="Also save the metrics as JSON.")
    args = parser.parse_args()
    try:
        result = calibrate(args.human, args.judge)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    content = json.dumps(result, indent=2, allow_nan=False)
    print(content)
    if args.output:
        args.output.write_text(content + "\n", encoding="utf-8")
    status = "[green]PASS[/green]" if result["passed"] else "[red]FAIL[/red]"
    Console(stderr=True).print(
        f"Pilot metrics {status} · {result['matched']} matched samples · "
        "required Spearman rho ≥ 0.80 and collapse accuracy ≥ 92%. "
        "Use formal_calibration.py for independent, double-reviewed acceptance."
    )
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
