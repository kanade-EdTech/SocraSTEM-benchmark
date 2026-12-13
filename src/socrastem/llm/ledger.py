"""One durable reservation per wire attempt. Never log provider bodies or headers."""

import json
import os
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field

from socrastem.core.storage import lock_output, write_snapshot
from socrastem.models.conversation import SampleKey


class LimitReached(ValueError):
    pass


class Watermark(BaseModel, extra="forbid"):
    used: int = Field(ge=0)
    last_id: str | None
    limit: int | None = Field(ge=0)


class Reservation(BaseModel, extra="forbid"):
    request: int = Field(ge=1, strict=True)
    request_id: str | None = None
    run_id: str | None = None
    key: SampleKey | None = None
    role: str = "unknown"
    endpoint: str | None = None
    turn: int | None = Field(None, ge=1)
    attempt: int = 1
    retry: int = 0
    mode: str = "unknown"
    thinking: str = "unknown"
    limit: int | None = None
    time: str | None = None


class RequestUpdate(BaseModel, extra="forbid"):
    ids: list[str] = Field(min_length=1)
    status: int | None = None
    elapsed_ms: int | None = Field(None, ge=0)
    finish: str | None = None
    prompt_tokens: int | None = Field(None, ge=0)
    completion_tokens: int | None = Field(None, ge=0)
    cost_usd: float | None = Field(None, ge=0, allow_inf_nan=False)
    validation: str | None = None
    error: str | None = None
    sample_saved: bool | None = None


def reservations(path: Path) -> list[Reservation]:
    if not path.exists():
        return []
    data = path.read_bytes()
    if data.startswith(b'{"request": 1}'):
        # Early desktop logs sometimes used literal backslash-n between records.
        data = data.replace(b"}\\n", b"}\n")
    if data and not data.endswith(b"\n"):
        raise ValueError("Incomplete request ledger")
    rows = []
    ids = set()
    for index, line in enumerate(data.splitlines(), 1):
        try:
            row = Reservation.model_validate_json(line)
        except ValueError:
            raise ValueError(f"Invalid request ledger at line {index}") from None
        if row.request != index or (row.request_id and row.request_id in ids):
            raise ValueError("Invalid request sequence")
        rows.append(row)
        ids.add(row.request_id)
    return rows


def checkpoint(path: Path, rows: list[Reservation]) -> Watermark:
    state = path.parent / ".ledger" / "state.json"
    if state.exists():
        saved = Watermark.model_validate_json(state.read_bytes())
        if len(rows) < saved.used or (
            saved.used and rows[saved.used - 1].request_id != saved.last_id
        ):
            raise ValueError("Request ledger rolled back")
        if len(rows) == saved.used:
            return saved
    return Watermark(
        used=len(rows),
        last_id=rows[-1].request_id if rows else None,
        limit=rows[-1].limit if rows else None,
    )


def requests_used(path: Path) -> int:
    return checkpoint(path, reservations(path)).used


def _append(path: Path, data: dict[str, Any]) -> None:
    with path.open("ab") as stream:
        stream.write((json.dumps(data, ensure_ascii=False) + "\n").encode("utf-8"))
        stream.flush()
        os.fsync(stream.fileno())


@dataclass
class Ledger:
    directory: Path
    run_id: str
    limit: int | None
    used: int
    counts: Counter[tuple[SampleKey | None, str, str | None]]


@dataclass
class Sample:
    key: SampleKey | None
    mode: str
    transport_retry: int = 0
    ids: list[str] = field(default_factory=list)


request_cap: ContextVar[int | None] = ContextVar("request_cap", default=None)
_active: ContextVar[Ledger | None] = ContextVar("ledger", default=None)
_sample: ContextVar[Sample | None] = ContextVar("sample", default=None)


@contextmanager
def accounting(directory: Path, run_id: str, limit: int | None = None) -> Iterator[None]:
    with lock_output(directory / ".ledger"):
        rows = reservations(directory / "requests.jsonl")
        cap = request_cap.get() if limit is None else limit
        state = checkpoint(directory / "requests.jsonl", rows)
        if cap is None:
            cap = state.limit
        state.limit = cap
        write_snapshot(directory / ".ledger" / "state.json", state)
        events = directory / "request_events.jsonl"
        if events.exists():
            with events.open("r+b") as stream:
                while line := stream.readline():
                    if not line.endswith(b"\n"):
                        stream.truncate(stream.tell() - len(line))
                        break
        counts = Counter((r.key, r.role, r.endpoint) for r in rows)
        token = _active.set(Ledger(directory, run_id, cap, len(rows), counts))
        try:
            yield
        finally:
            _active.reset(token)


@contextmanager
def sample(key: SampleKey | None, mode: str) -> Iterator[None]:
    current = Sample(key, mode)
    token = _sample.set(current)
    try:
        yield
    except BaseException:
        _saved(current, False)
        raise
    else:
        _saved(current, True)
    finally:
        _sample.reset(token)


def _saved(current: Sample, success: bool) -> None:
    if (ledger := _active.get()) and current.ids:
        _append(
            ledger.directory / "request_events.jsonl",
            RequestUpdate(ids=current.ids, sample_saved=success).model_dump(exclude_unset=True),
        )


def judge_mode(mode: str, *, transport_retry: int = 0) -> None:
    if current := _sample.get():
        current.mode = mode
        current.transport_retry = transport_retry


def check_capacity() -> None:
    ledger = _active.get()
    if ledger and ledger.limit is not None and ledger.used >= ledger.limit:
        raise LimitReached("Request limit reached")


def reserve(
    role: str, endpoint: str, thinking: str, retry: int, turn: int | None = None
) -> int | None:
    ledger, current = _active.get(), _sample.get()
    if not ledger:
        return None
    if not current:
        raise ValueError("Missing sample context")
    check_capacity()
    key = (current.key, role, endpoint)
    row = Reservation(
        request=ledger.used + 1,
        request_id=uuid4().hex,
        run_id=ledger.run_id,
        key=current.key,
        role=role,
        endpoint=endpoint,
        retry=retry + current.transport_retry,
        turn=turn,
        attempt=ledger.counts[key] + 1,
        mode=current.mode,
        thinking=thinking,
        limit=ledger.limit,
        time=datetime.now(UTC).isoformat(),
    )
    assert row.request_id
    _append(ledger.directory / "requests.jsonl", row.model_dump(mode="json"))
    ledger.used += 1
    ledger.counts[key] += 1
    write_snapshot(
        ledger.directory / ".ledger" / "state.json",
        Watermark(used=ledger.used, last_id=row.request_id, limit=ledger.limit),
    )
    current.ids.append(row.request_id)
    return row.request


def last_request_id() -> str | None:
    current = _sample.get()
    return current.ids[-1] if current and current.ids else None


def include_saved_request(request_id: str | None) -> None:
    """Attach a completed request reused after an interruption."""
    current = _sample.get()
    if current and request_id and request_id not in current.ids:
        current.ids.append(request_id)


def update(**fields: str | float | None) -> None:
    ledger, current = _active.get(), _sample.get()
    if ledger and current and current.ids:
        entry = RequestUpdate.model_validate({"ids": [current.ids[-1]], **fields})
        _append(ledger.directory / "request_events.jsonl", entry.model_dump(exclude_unset=True))
