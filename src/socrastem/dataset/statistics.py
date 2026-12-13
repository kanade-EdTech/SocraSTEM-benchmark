from collections import Counter
from collections.abc import Sequence
from typing import TypedDict

from socrastem.models.conversation import PersonaType
from socrastem.models.problem import Problem

SUBJECT_PERCENT = {"math": 40, "physics": 40, "chemistry": 10, "cs": 10}


class DatasetStats(TypedDict):
    total: int
    by_subject: dict[str, int]
    by_difficulty: dict[str, int]
    by_language: dict[str, int]
    solution_path_counts: dict[int, int]
    mean_checkpoints_per_path: float
    misconception_coverage: dict[str, float]
    target_size: int
    subject_targets: dict[str, int]
    subject_gaps: dict[str, int]


def summarize(problems: Sequence[Problem], target_size: int) -> DatasetStats:
    if not problems or target_size < 1:
        raise ValueError("expected a nonempty dataset and a positive target size")
    # Allocate leftover slots by largest remainder, breaking ties in subject order.
    quotas = {
        subject: divmod(target_size * percent, 100) for subject, percent in SUBJECT_PERCENT.items()
    }
    targets = {subject: whole for subject, (whole, _) in quotas.items()}
    leftover = target_size - sum(targets.values())
    for subject in sorted(quotas, key=lambda subject: -quotas[subject][1])[:leftover]:
        targets[subject] += 1

    counts = Counter(problem.subject for problem in problems)
    subjects = {subject: counts[subject] for subject in SUBJECT_PERCENT}
    checkpoints = [len(path.checkpoints) for problem in problems for path in problem.solution_paths]
    coverage: Counter[str] = Counter()
    all_personas = set(PersonaType)
    for problem in problems:
        present = {item.trigger_persona for item in problem.common_misconceptions}
        coverage.update(present)
        if present == all_personas:
            coverage["all_three"] += 1
    total = len(problems)
    return {
        "total": total,
        "by_subject": subjects,
        "by_difficulty": dict(Counter(problem.difficulty for problem in problems)),
        "by_language": dict(Counter(problem.language for problem in problems)),
        "solution_path_counts": dict(
            sorted(Counter(len(p.solution_paths) for p in problems).items())
        ),
        "mean_checkpoints_per_path": sum(checkpoints) / len(checkpoints),
        "misconception_coverage": {
            persona: coverage[persona] / total for persona in [*PersonaType, "all_three"]
        },
        "target_size": target_size,
        "subject_targets": targets,
        "subject_gaps": {
            subject: max(0, targets[subject] - count) for subject, count in subjects.items()
        },
    }
