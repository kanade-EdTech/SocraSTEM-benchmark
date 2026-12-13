"""Summarize one or more SocraSTEM datasets and their subject quotas."""

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

from rich.console import Console
from rich.table import Table

from socrastem.dataset.statistics import DatasetStats, summarize
from socrastem.models.problem import load_problems


def print_summary(stats: DatasetStats) -> None:
    table = Table(title=f"Dataset statistics · {stats['total']} problems")
    table.add_column("Metric")
    table.add_column("Distribution")
    for label, counts in (
        ("Subject", stats["by_subject"]),
        ("Difficulty", stats["by_difficulty"]),
        ("Language", stats["by_language"]),
        ("Solution paths per problem", stats["solution_path_counts"]),
        (f"Subject gaps (target {stats['target_size']})", stats["subject_gaps"]),
    ):
        table.add_row(label, " · ".join(f"{key} {value}" for key, value in counts.items()))
    table.add_row("Mean checkpoints per path", f"{stats['mean_checkpoints_per_path']:.2f}")
    rates = stats["misconception_coverage"]
    table.add_row("Misconception coverage", " · ".join(f"{k} {v:.1%}" for k, v in rates.items()))
    Console(stderr=True).print(table)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset_paths", type=Path, nargs="+", help="Dataset directories or files.")
    parser.add_argument("--target-size", type=int, default=300)
    args = parser.parse_args(argv)
    if args.target_size < 1:
        parser.error("--target-size must be positive")
    try:
        problems = [problem for path in args.dataset_paths for problem in load_problems(path)]
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    stats = summarize(problems, args.target_size)
    print(json.dumps(stats, indent=2))
    print_summary(stats)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
