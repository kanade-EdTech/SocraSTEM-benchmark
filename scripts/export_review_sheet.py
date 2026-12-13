import argparse
from collections.abc import Sequence
from pathlib import Path

from socrastem.calibration.blind_review import export_sheet, unblind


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
