"""Opt-in recovery of completed dialogue turns under a fixed request budget."""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from socrastem.core.storage import write_snapshot
from socrastem.llm import ledger
from socrastem.llm.base import AsyncLLMClient, LLMResponse
from socrastem.models.conversation import SampleKey


class TurnCheckpoint(BaseModel, extra="forbid"):
    digest: str
    request_id: str
    response: LLMResponse


@dataclass
class CheckpointClient:
    client: AsyncLLMClient
    directory: Path
    run_id: str
    key: SampleKey
    role: str

    async def complete(self, messages: list[dict[str, str]], **kwargs: Any) -> LLMResponse:
        serialized = json.dumps(
            [self.run_id, self.key, self.role, messages, kwargs], sort_keys=True, ensure_ascii=False
        )
        digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
        path = self.directory / (digest + ".json")
        if path.exists():
            saved = TurnCheckpoint.model_validate_json(path.read_bytes())
            if saved.digest != digest:
                raise ValueError("Mismatched dialogue checkpoint")
            ledger.include_saved_request(saved.request_id)
            return saved.response
        response = await self.client.complete(messages, **kwargs)
        request_id = ledger.last_request_id()
        if request_id:
            self.directory.mkdir(parents=True, exist_ok=True)
            write_snapshot(
                path, TurnCheckpoint(digest=digest, request_id=request_id, response=response)
            )
        return response
