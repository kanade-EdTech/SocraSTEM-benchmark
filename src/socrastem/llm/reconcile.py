"""Read-only accounting for current request IDs and legacy serial desktop logs."""

from collections import defaultdict
from pathlib import Path
from typing import Any

from pydantic import Field

from socrastem.core.snapshot import RunSnapshot
from socrastem.llm.ledger import RequestUpdate, Reservation, checkpoint, reservations
from socrastem.simulator.file_client import is_file_student


class Event(RequestUpdate, extra="ignore"):
    """Also read legacy desktop events which predate the ID list."""

    ids: list[str] = Field(default_factory=list)
    event: str | None = None
    request: int | None = None


def _events(path: Path) -> list[Event]:
    if not path.exists():
        return []
    result = []
    for number, line in enumerate(path.read_bytes().splitlines(keepends=True), 1):
        if not line.endswith(b"\n"):
            break
        try:
            result.append(Event.model_validate_json(line))
        except ValueError:
            raise ValueError(f"Invalid {path.name} at line {number}") from None
    return result


def _legacy(
    directory: Path, rows: dict[int, Reservation], updates: dict[str, dict[str, Any]]
) -> None:
    # The old serial writer had no request UUIDs. Only infer tutor when the
    # simulator was external and therefore never used HTTP.
    manifest = directory / "run.json"
    external = manifest.exists() and is_file_student(
        RunSnapshot.model_validate_json(manifest.read_bytes()).models.simulator
    )
    current = None
    judge = False
    for e in _events(directory / "events.jsonl"):
        if e.event == "judge_attempt":
            judge = True
        if e.event == "reserved":
            current = rows.get(e.request or 0)
            if current:
                current.role = "judge" if judge else ("tutor" if external else "unknown")
            judge = False
        elif current:
            data = updates[f"legacy-{current.request}"]
            if e.event == "http_response":
                data["status"] = e.status
            elif e.event == "completion":
                data.update(prompt_tokens=e.prompt_tokens, completion_tokens=e.completion_tokens)
            elif e.event in {"invalid_assessment", "validated"}:
                data["validation"] = "ok" if e.event == "validated" else "invalid"


def request_details(directory: Path) -> list[tuple[Reservation, dict[str, Any]]]:
    """Merge sparse request events once per reservation, including rejected votes."""
    if not directory.is_dir():
        raise ValueError("Missing run directory")
    rows = reservations(directory / "requests.jsonl")
    updates: dict[str, dict[str, Any]] = defaultdict(dict)
    legacy = {row.request: row for row in rows if not row.request_id}
    if legacy:
        _legacy(directory, legacy, updates)
    ids = {row.request_id for row in rows if row.request_id}
    for event in _events(directory / "request_events.jsonl"):
        for request_id in event.ids:
            if request_id not in ids:
                raise ValueError("Request ledger missing a reservation")
            updates[request_id].update(event.model_dump(exclude_unset=True, exclude={"ids"}))
    return [(row, updates[row.request_id or f"legacy-{row.request}"]) for row in rows]


def reconcile(directory: Path) -> dict[str, Any]:
    details = request_details(directory)
    rows = [row for row, _ in details]
    roles: dict[str, dict[str, int | float]] = {}
    for r, info in details:
        stats = roles.setdefault(
            r.role,
            {
                "requests": 0,
                "unknown_status": 0,
                "failed": 0,
                "valid": 0,
                "invalid": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "missing_prompt": 0,
                "missing_completion": 0,
                "known_cost_usd": 0.0,
                "missing_cost": 0,
                "invalid_completion_tokens": 0,
                "unknown_save": 0,
                "unsaved": 0,
            },
        )
        stats["requests"] += 1
        stats["unknown_status"] += int(info.get("status") is None)
        stats["failed"] += int(bool(info.get("error")) or (info.get("status") or 0) >= 400)
        stats["unknown_save"] += int(info.get("sample_saved") is None)
        stats["unsaved"] += int(info.get("sample_saved") is False)
        stats["valid"] += int(info.get("validation") == "ok")
        if info.get("validation") not in {None, "pending", "ok"}:
            stats["invalid"] += 1
            stats["invalid_completion_tokens"] += info.get("completion_tokens") or 0
        for col in ("prompt", "completion"):
            value = info.get(col + "_tokens")
            stats[col + "_tokens"] += value or 0
            stats["missing_" + col] += int(value is None)
        stats["known_cost_usd"] += info.get("cost_usd") or 0
        stats["missing_cost"] += int(info.get("cost_usd") is None)
    return {
        "requests": len(rows),
        "last_limit": checkpoint(directory / "requests.jsonl", rows).limit,
        "legacy_requests": sum(not r.request_id for r in rows),
        "roles": roles,
    }
