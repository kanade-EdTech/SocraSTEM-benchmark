"""Check for exact and near-duplicate statements across SocraSTEM splits."""

import argparse
import json
from collections.abc import Sequence
from pathlib import Path
from typing import NoReturn

from socrastem.dataset.fingerprint import find_matches, fingerprints


class SafeArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # argparse diagnostics can echo supplied values, including private paths.
        self.exit(2, "Invalid arguments. See --help.\n")


def main(argv: Sequence[str] | None = None) -> int:
    parser = SafeArgumentParser(prog="check_contamination.py", description=__doc__)
    parser.add_argument("--public", type=Path, nargs="+", required=True)
    parser.add_argument("--private", type=Path, nargs="+", required=True)
    parser.add_argument("--threshold", type=float, default=0.75)
    args = parser.parse_args(argv)
    if not 0 < args.threshold <= 1:
        parser.exit(2, "--threshold must be in (0, 1].\n")
    try:
        public = fingerprints(args.public)
    except (OSError, ValueError, RecursionError):
        parser.exit(2, "Could not read or validate the public dataset.\n")
    try:
        private = fingerprints(args.private)
    except (OSError, ValueError, RecursionError):
        parser.exit(2, "Could not read or validate the private dataset.\n")
    matches = find_matches(public, private, args.threshold)
    print(json.dumps(matches, indent=2))
    return int(bool(matches))


if __name__ == "__main__":
    raise SystemExit(main())
