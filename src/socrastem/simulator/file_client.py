"""Atomic, sample-bound exchange for a student running outside this process."""

import asyncio
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from typing import Annotated, Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field, ValidationError

from socrastem.core.config import Endpoint
from socrastem.core.storage import json_signature
from socrastem.llm.base import LLMResponse
from socrastem.llm.retry import record_event
from socrastem.models.conversation import SampleKey, TokenUsage
from socrastem.simulator.isolation import check_text

FILE_STUDENT_URL = "agent://isolated-student"
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


def is_file_student(endpoint: Endpoint) -> bool:
    return endpoint.base_url_env is None and endpoint.base_url == FILE_STUDENT_URL


class StudentMessage(BaseModel, extra="forbid"):
    role: Literal["system", "user", "assistant"]
    content: str


class StudentRequest(BaseModel, extra="forbid", strict=True):
    sample_id: Digest
    turn: int = Field(ge=1)
    messages: list[StudentMessage] = Field(min_length=1)

    @property
    def request_id(self) -> str:
        return hashlib.sha256(json_signature(self)).hexdigest()


class StudentReply(BaseModel, extra="forbid", strict=True):
    request_id: Digest
    turn: int = Field(ge=1)
    text: str = Field(min_length=1)


def _publish(path: Path, model: BaseModel) -> None:
    temporary = path.with_name(f".{uuid4().hex}.tmp")
    try:
        temporary.write_bytes(model.model_dump_json(indent=2).encode("utf-8"))
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _check_reply(text: str, turn: int) -> None:
    check_text(text, turn=turn, role="student")
    if not text.strip() or text.strip() == "[RESOLVED]":
        raise ValueError(f"Empty student reply at turn {turn}")


def submit_reply(request_path: Path) -> Path:
    """Publish the finished reply.txt beside its immutable request. Keep the source."""
    request_path = request_path.resolve()
    try:
        request = StudentRequest.model_validate_json(request_path.read_bytes())
    except ValidationError:
        raise ValueError("Invalid student request file") from None
    directory = request_path.parent
    if request_path.name != "request.json" or directory.name != request.request_id:
        raise ValueError("Student request digest mismatch")
    text = (directory / "reply.txt").read_bytes().decode("utf-8-sig")
    _check_reply(text, request.turn)
    reply = StudentReply(request_id=request.request_id, turn=request.turn, text=text)
    destination = directory / "response.json"
    _publish(destination, reply)
    return destination


@dataclass(frozen=True)
class FileStudentClient:
    directory: Path
    sample_id: str
    timeout_seconds: float

    @classmethod
    def for_sample(
        cls, directory: Path, key: SampleKey, timeout_seconds: float
    ) -> "FileStudentClient":
        # A fresh attempt cannot consume an old reply, even for identical first turns.
        identity = json.dumps([key, uuid4().hex], ensure_ascii=False).encode("utf-8")
        return cls(directory, hashlib.sha256(identity).hexdigest(), timeout_seconds)

    async def complete(self, messages: list[dict[str, str]], **kwargs: Any) -> LLMResponse:
        turn = kwargs["metadata"]["turn"]
        for message in messages:
            check_text(message["content"], turn=turn, role=message["role"])
        request = StudentRequest(
            sample_id=self.sample_id,
            turn=turn,
            messages=[StudentMessage.model_validate(m) for m in messages],
        )
        request_id = request.request_id
        folder = self.directory / request_id
        folder.mkdir(parents=True, exist_ok=True)
        start = perf_counter()
        _publish(folder / "request.json", request)
        record_event("student_waiting", request_id=request_id, turn=turn)
        path = folder / "response.json"
        try:
            async with asyncio.timeout(self.timeout_seconds):
                while not path.is_file():
                    await asyncio.sleep(0.1)
        except TimeoutError:
            record_event(
                "student_reply_rejected", request_id=request_id, turn=turn, reason="timeout"
            )
            raise TimeoutError(f"Student reply timed out for {request_id}, turn {turn}") from None
        try:
            reply = StudentReply.model_validate_json(path.read_bytes())
        except ValidationError:
            record_event(
                "student_reply_rejected", request_id=request_id, turn=turn, reason="invalid"
            )
            raise ValueError(f"Invalid student response file for {request_id}") from None
        if reply.request_id != request_id or reply.turn != turn:
            record_event(
                "student_reply_rejected", request_id=request_id, turn=turn, reason="mismatch"
            )
            raise ValueError(f"Student reply mismatch for {request_id}, turn {turn}")
        _check_reply(reply.text, turn)
        record_event("student_reply_received", request_id=request_id, turn=turn)
        return LLMResponse(reply.text, TokenUsage(), latency_ms=(perf_counter() - start) * 1000)
