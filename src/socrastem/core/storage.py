import json
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO, Generic, TypeVar

from pydantic import BaseModel

from socrastem.models.conversation import SampleKey, TrajectoryRecord


@contextmanager
def lock_output(directory: Path) -> Iterator[None]:
    """Serialize commands that mutate the same output directory."""
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".lock").open("a+b") as stream:
        stream.seek(0)
        try:
            _lock(stream)
        except OSError as exc:
            raise ValueError(f"another command is using {directory}") from exc
        try:
            yield
        finally:
            _unlock(stream)


def _lock(stream: BinaryIO) -> None:
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(stream: BinaryIO) -> None:
    if os.name == "nt":
        import msvcrt

        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(stream, fcntl.LOCK_UN)


def invalidate_reports(directory: Path) -> None:
    for name in ("report.md", "report.html"):
        (directory / name).unlink(missing_ok=True)


def write_snapshot(path: Path, model: BaseModel) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(model.model_dump_json(indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


Record = TypeVar("Record", bound=TrajectoryRecord)


class JsonlStore(Generic[Record]):
    def __init__(
        self,
        path: Path,
        model: type[Record],
        *,
        repair_tail: bool = False,
        before_first_append: Callable[[Path], None] | None = None,
    ) -> None:
        self.path = path
        self._before_first_append = before_first_append
        self.records: dict[SampleKey, Record] = {}
        if not path.exists():
            return
        # Binary offsets are needed to truncate a partially written UTF-8 record.
        with path.open("r+b" if repair_tail else "rb") as stream:
            while raw := stream.readline():
                if not raw.strip():
                    continue
                try:
                    record = model.model_validate_json(raw.decode("utf-8"))
                except (ValueError, UnicodeError) as exc:
                    if repair_tail and not raw.endswith(b"\n"):
                        stream.truncate(stream.tell() - len(raw))
                        break
                    raise ValueError(f"invalid record in {path} at byte {stream.tell()}") from exc
                if record.key in self.records:
                    raise ValueError(f"duplicate sample key in {path}: {record.key}")
                self.records[record.key] = record
                if repair_tail and not raw.endswith(b"\n"):
                    stream.write(b"\n")
                    break

    def append(self, record: Record) -> None:
        if record.key in self.records:
            return
        if self._before_first_append is not None:
            self._before_first_append(self.path.parent)
            self._before_first_append = None
        with self.path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(record.model_dump_json() + "\n")
        self.records[record.key] = record


def json_signature(model: BaseModel) -> bytes:
    return json.dumps(
        model.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
    ).encode("utf-8")
