import argparse
import asyncio
import json
from collections.abc import Sequence
from pathlib import Path
from time import perf_counter
from typing import TypeVar
from uuid import uuid4

import httpx
import yaml

from socrastem.core.config import Endpoint, ModelsConfig, load_config
from socrastem.core.dataset_validation import validate_dataset, validation_json
from socrastem.core.llm_client import OpenAICompatibleClient
from socrastem.core.run_plan import plan_scenarios
from socrastem.llm import ledger
from socrastem.models.conversation import PersonaType, TrackType
from socrastem.simulator.file_client import is_file_student

Choice = TypeVar("Choice", TrackType, PersonaType)


def choices(value: str, enum: type[Choice]) -> list[Choice]:
    return list(dict.fromkeys(enum(part.strip()) for part in value.split(",")))


def positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def endpoints(config: ModelsConfig) -> list[tuple[str, Endpoint]]:
    return [
        *(("tutor", target) for target in config.targets),
        ("simulator", config.simulator),
        *(("judge", judge) for judge in config.judges),
    ]


def check_environment(config: ModelsConfig) -> list[str]:
    errors = []
    for role, endpoint in endpoints(config):
        if role == "simulator" and is_file_student(endpoint):
            continue
        values = {}
        for name in dict.fromkeys(
            (endpoint.base_url_env, endpoint.model_env, endpoint.api_key_env)
        ):
            try:
                values[name] = endpoint.env(name)
            except ValueError as exc:
                errors.append(f"{role}: {exc}")
        if endpoint.base_url_env is not None and endpoint.base_url_env not in values:
            continue
        try:
            url = httpx.URL(
                values[endpoint.base_url_env] if endpoint.base_url_env else endpoint.base_url
            )
            if url.scheme not in {"http", "https"} or not url.host or url.userinfo:
                raise ValueError
        except (ValueError, httpx.InvalidURL):
            errors.append(f"{role} {endpoint.id}: expected an HTTP(S) base URL without userinfo")
    return errors


def estimate(
    config: ModelsConfig,
    problems: int,
    tracks: Sequence[TrackType],
    personas: Sequence[PersonaType],
    avg_turns: int,
    avg_tokens: int,
) -> dict[str, object]:
    turns = min(avg_turns, config.defaults.max_turns)
    scenarios = plan_scenarios(config.defaults, tracks, personas)
    track_turns = {
        TrackType.TRACK1: 1,
        TrackType.TRACK2: turns,
        TrackType.TRACK3: config.defaults.max_turns,
    }
    per_target_calls = problems * sum(track_turns[s.track] for s in scenarios)
    per_target_simulator_calls = problems * sum(
        track_turns[s.track] for s in scenarios if s.track != TrackType.TRACK1
    )
    samples = problems * len(scenarios) * len(config.targets)
    counts = {
        "tutor": per_target_calls,
        "simulator": per_target_simulator_calls * len(config.targets),
        "judge": samples,
    }
    details = []
    total_low = total_high = 0.0
    unpriced = 0
    for role, endpoint in endpoints(config):
        calls = counts[role]
        prompt_rate = endpoint.prompt_usd_per_million
        completion_rate = endpoint.completion_usd_per_million
        cost = None
        if calls == 0:
            cost = [0.0, 0.0]
        elif prompt_rate is not None and completion_rate is not None:
            volume = calls * avg_tokens / 1_000_000
            cost = [
                volume * min(prompt_rate, completion_rate),
                volume * max(prompt_rate, completion_rate),
            ]
            total_low += cost[0]
            total_high += cost[1]
        else:
            unpriced += calls
        details.append({"role": role, "id": endpoint.id, "calls": calls, "cost_usd": cost})
    calls_by_role = {
        "tutor": counts["tutor"] * len(config.targets),
        "simulator": counts["simulator"],
        "judge": samples * len(config.judges),
    }
    return {
        "problems": problems,
        "samples": samples,
        "calls": calls_by_role,
        "total_calls": sum(calls_by_role.values()),
        "avg_turns": turns,
        "avg_tokens_per_call": avg_tokens,
        "priced_cost_usd": [total_low, total_high],
        "total_cost_usd": None if unpriced else [total_low, total_high],
        "unpriced_calls": unpriced,
        "endpoints": details,
    }


def _json_object(text: str) -> bool:
    try:
        return isinstance(json.loads(text), dict)
    except ValueError:
        return False


async def probe_endpoints(
    config: ModelsConfig,
    http: httpx.AsyncClient,
) -> list[dict[str, object]]:
    results = []
    defaults = config.defaults.model_copy(update={"retry_attempts": 1})
    for role, endpoint in endpoints(config):
        if role == "simulator" and is_file_student(endpoint):
            continue
        result: dict[str, object] = {"role": role, "id": endpoint.id}
        response_format = {"type": "json_object"} if role == "judge" else None
        start = perf_counter()
        try:
            with ledger.sample(None, "probe_" + role):
                client = OpenAICompatibleClient(http, endpoint, defaults)
                reply = await client.complete(
                    [
                        {
                            "role": "system",
                            "content": "Return JSON only." if response_format else "Reply briefly.",
                        },
                        {
                            "role": "user",
                            "content": 'Return {"ok": true}.' if response_format else "Reply OK.",
                        },
                    ],
                    response_format=response_format,
                )
                if response_format and not _json_object(reply.text):
                    ledger.update(validation="invalid_probe")
                    raise ValueError("expected JSON object")
                result["ok"] = True
        except httpx.HTTPStatusError as exc:
            result.update(ok=False, error=f"HTTP {exc.response.status_code}")
        except (httpx.HTTPError, ValueError, httpx.InvalidURL) as exc:
            # Exception details can contain headers, URLs, or response contents.
            result.update(ok=False, error=type(exc).__name__)
        result["latency_ms"] = round((perf_counter() - start) * 1000, 2)
        results.append(result)
    return results


async def live_probe(config: ModelsConfig) -> list[dict[str, object]]:
    async with httpx.AsyncClient() as http:
        return await probe_endpoints(config, http)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate and estimate a SocraSTEM live run.")
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--tracks", default="track1,track2,track3")
    parser.add_argument("--personas", default="novice,intermediate,advanced")
    parser.add_argument(
        "--avg-turns",
        type=positive_int,
        default=5,
        help="Estimated Track 2 turns (default: 5). Track 3 runs max_turns.",
    )
    parser.add_argument(
        "--avg-tokens-per-call",
        type=positive_int,
        default=2000,
        help="Combined input and output tokens per request (default: 2000).",
    )
    parser.add_argument("--request-limit", type=positive_int)
    parser.add_argument("--validation-attempts", type=int, choices=(1, 2), default=2)
    parser.add_argument("--output", type=Path, help="Share the request ledger with run and judge")
    parser.add_argument("--probe", action="store_true", help="Send one API request per endpoint.")
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config, ModelsConfig)
    except (OSError, ValueError, yaml.YAMLError):
        parser.error(f"cannot load or validate model config {args.config}")
    try:
        tracks = choices(args.tracks, TrackType)
        personas = choices(args.personas, PersonaType)
    except ValueError as exc:
        parser.error(str(exc))
    count, diagnostics = validate_dataset(args.dataset, fail_on_duplicates=True)
    if any(item.level == "error" for item in diagnostics):
        parser.exit(2, validation_json(count, diagnostics) + "\n")
    errors = check_environment(config)
    if errors:
        parser.error("\n".join(errors))
    try:
        summary = estimate(
            config, count, tracks, personas, args.avg_turns, args.avg_tokens_per_call
        )
    except ValueError as exc:
        parser.error(str(exc))
    worst = estimate(
        config, count, tracks, personas, config.defaults.max_turns, args.avg_tokens_per_call
    )["calls"]
    retries = config.defaults.retry_attempts
    probes = []
    external = is_file_student(config.simulator)
    probe_count = len(endpoints(config)) - int(external) if args.probe else 0

    def wire_calls(calls: dict[str, int], attempts: int, judge_attempts: int) -> int:
        students = 0 if external else calls["simulator"]
        return (
            (calls["tutor"] + students) * attempts + calls["judge"] * judge_attempts + probe_count
        )

    prior = ledger.reservations(args.output / "requests.jsonl") if args.output else []
    limit = (
        args.request_limit
        if args.request_limit is not None
        else (
            ledger.checkpoint(args.output / "requests.jsonl", prior).limit if args.output else None
        )
    )
    summary.update(
        normal_http_requests=wire_calls(summary["calls"], 1, 1),
        max_http_requests=wire_calls(worst, retries, args.validation_attempts),
        authorized_limit=limit,
        already_reserved=len(prior),
        probe_requests=probe_count,
    )
    if args.probe:
        output = args.output or Path("runs") / ("probe_" + uuid4().hex)
        with ledger.accounting(output, output.name, limit):
            probes = asyncio.run(live_probe(config))
        summary["ledger_directory"] = str(output)
        summary["probes"] = probes
    print(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False))
    return int(any(not item["ok"] for item in probes))


if __name__ == "__main__":
    raise SystemExit(main())
