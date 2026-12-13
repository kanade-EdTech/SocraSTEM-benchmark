"""Comparable statement fingerprints for within- and cross-split checks."""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import TypedDict

from socrastem.models.problem import load_problems


def normalize_statement(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def statement_grams(text: str) -> set[str]:
    """Return character 5-grams of the case-folded word characters."""
    return _grams(normalize_statement(text))


def _grams(normalized: str) -> set[str]:
    compact = "".join(re.findall(r"\w", normalized))
    return {compact[index : index + 5] for index in range(len(compact) - 4)} or {compact}


def jaccard_similarity(left: set[str], right: set[str]) -> float:
    common = len(left & right)
    union = len(left) + len(right) - common
    return common / union if union else 1.0


@dataclass(frozen=True)
class Fingerprint:
    problem_id: str
    digest: str
    grams: set[str]


class Match(TypedDict):
    public_id: str
    private_id: str
    exact_match: bool
    jaccard: float
    public_fingerprint: str
    private_fingerprint: str


def fingerprints(paths: Sequence[Path]) -> list[Fingerprint]:
    result = []
    for path in paths:
        for problem in load_problems(path):
            normalized = normalize_statement(problem.statement)
            digest = sha256(normalized.encode("utf-8")).hexdigest()
            result.append(Fingerprint(problem.id, digest, _grams(normalized)))
    return result


def find_matches(
    public: Sequence[Fingerprint], private: Sequence[Fingerprint], threshold: float
) -> list[Match]:
    matches: list[Match] = []
    for left in public:
        for right in private:
            exact = left.digest == right.digest
            jaccard = jaccard_similarity(left.grams, right.grams)
            if exact or jaccard >= threshold:
                matches.append(
                    {
                        "public_id": left.problem_id,
                        "private_id": right.problem_id,
                        "exact_match": exact,
                        "jaccard": jaccard,
                        "public_fingerprint": left.digest[:12],
                        "private_fingerprint": right.digest[:12],
                    }
                )
    return matches
