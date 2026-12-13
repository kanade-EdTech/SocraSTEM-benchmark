import asyncio
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from time import perf_counter

import httpx

from socrastem.llm import ledger

before_request: ContextVar[Callable[[], None] | None] = ContextVar("before_request", default=None)
event_sink: ContextVar[Callable[[str, dict[str, str | int]], None] | None] = ContextVar(
    "event_sink", default=None
)


def record_event(event: str, **fields: str | int) -> None:
    """Emit only controlled diagnostic fields, never request or response bodies."""
    if sink := event_sink.get():
        sink(event, fields)


async def request_with_retry(
    send: Callable[[], Awaitable[httpx.Response]],
    attempts: int,
    *,
    role: str = "unknown",
    endpoint: str = "unknown",
    thinking: str = "default",
    turn: int | None = None,
) -> httpx.Response:
    """Retry transport failures, throttling and server errors only."""
    for attempt in range(attempts):
        if callback := before_request.get():
            callback()
        seq = ledger.reserve(role, endpoint, thinking, attempt, turn)
        if seq:
            record_event("reserved", request=seq)
        start = perf_counter()
        try:
            response = await send()
            ledger.update(
                status=response.status_code, elapsed_ms=int((perf_counter() - start) * 1000)
            )
            record_event("http_response", status=response.status_code)
            response.raise_for_status()
            return response
        except asyncio.CancelledError:
            ledger.update(error="interrupted", elapsed_ms=int((perf_counter() - start) * 1000))
            raise
        except (httpx.TransportError, httpx.HTTPStatusError) as exc:
            if isinstance(exc, httpx.TransportError):
                ledger.update(
                    error="timeout" if isinstance(exc, httpx.TimeoutException) else "transport",
                    elapsed_ms=int((perf_counter() - start) * 1000),
                )
            if isinstance(exc, httpx.HTTPStatusError):
                status = exc.response.status_code
                if status != 429 and not 500 <= status < 600:
                    raise
            if attempt + 1 == attempts:
                raise
            await asyncio.sleep(0.25 * 2**attempt)
    raise ValueError("attempts must be positive")
