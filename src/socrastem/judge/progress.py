"""Durable per-trajectory, per-judge state for bounded corrections and resume."""

import hashlib
import os
from collections import Counter
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, Field, model_validator

from socrastem.core.storage import json_signature
from socrastem.judge.assessment_validator import Reason
from socrastem.models.conversation import RunMetadata, SampleKey, TrajectoryRecord
from socrastem.models.evaluation import JudgeVote

PROGRESS_FILE = "judge_progress.jsonl"


class VoteProgress(BaseModel, extra="forbid"):
    key: SampleKey
    trajectory_digest: str
    judge_index: int = Field(ge=1)
    judge_id: str
    attempt: int = Field(ge=1, le=2)
    mode: str
    status: Literal["started", "retry", "review", "accepted"]
    reason: Reason | None = None
    field: str = ""
    vote: JudgeVote | None = None
    metadata: RunMetadata

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if (self.status == "accepted") != (self.vote is not None):
            raise ValueError("Inconsistent judge vote")
        if self.vote and self.vote.judge_id != self.judge_id:
            raise ValueError("Judge identity mismatch")
        return self


def trajectory_digest(row: TrajectoryRecord) -> str:
    return hashlib.sha256(json_signature(row)).hexdigest()


class JudgeProgress:
    def __init__(self, path: Path | None = None, *, read_only: bool = False) -> None:
        self.path = path
        self.read_only = read_only
        self.latest: dict[tuple[SampleKey, int], VoteProgress] = {}
        if path is None or not path.exists():
            return
        with path.open("rb" if read_only else "r+b") as stream:
            while raw := stream.readline():
                try:
                    item = VoteProgress.model_validate_json(raw)
                except ValueError:
                    if not raw.endswith(b"\n"):
                        # A send cannot start until its 'started' line is durable.
                        if not read_only:
                            stream.truncate(stream.tell() - len(raw))
                        break
                    raise ValueError("Invalid judge progress record") from None
                if not read_only and not raw.endswith(b"\n"):
                    stream.write(b"\n")
                self._accept(item)

    def summary(self) -> dict[str, dict[str, int]]:
        states = self.latest.values()
        return {
            "votes": dict(Counter(item.status for item in states)),
            "review_reasons": dict(
                Counter(str(item.reason) for item in states if item.status == "review")
            ),
        }

    def _accept(self, item: VoteProgress) -> None:
        key = (item.key, item.judge_index)
        previous = self.latest.get(key)
        if not previous and (item.attempt != 1 or item.status != "started"):
            raise ValueError("Missing initial judge attempt")
        if previous and (
            previous.trajectory_digest != item.trajectory_digest
            or previous.judge_id != item.judge_id
            or previous.status in {"accepted", "review"}
            or (previous.status == "retry" and item.status not in {"started", "review"})
            or item.attempt != previous.attempt + int(item.status == "started")
        ):
            raise ValueError("Inconsistent judge progress sequence")
        self.latest[key] = item

    def record(self, item: VoteProgress) -> None:
        if self.read_only:
            raise ValueError("Read-only judge progress")
        self._accept(item)
        if self.path is None:
            return
        with self.path.open("ab") as stream:
            stream.write(item.model_dump_json().encode("utf-8") + b"\n")
            if not item.metadata.is_mock:
                stream.flush()
                os.fsync(stream.fileno())
