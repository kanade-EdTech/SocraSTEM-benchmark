"""Four-subject paired experiment. No network unless --live is supplied."""

import argparse
import asyncio
from contextlib import nullcontext
from pathlib import Path

from socrastem.calibration.paired import evaluate_pairs
from socrastem.calibration.paired_report import analyze
from socrastem.core.config import (
    Defaults,
    Endpoint,
    ModelsConfig,
    PersonasConfig,
    PromptsConfig,
    ScriptsConfig,
    load_config,
)
from socrastem.core.pilot import session_key
from socrastem.core.runner import run_benchmark
from socrastem.core.snapshot import RunSnapshot
from socrastem.core.storage import lock_output
from socrastem.models.conversation import PersonaType, TrackType
from socrastem.models.problem import load_problems

ROOT = Path(__file__).resolve().parents[1]
PROBLEMS = ("math_olympiad_001", "phys_olympiad_005", "chem_ap_001", "cs_ap_004")
MODEL = "deepseek-v4-flash"
GENERATION_LIMIT = 183
JUDGE_LIMIT = 96


def snapshot(mock: bool) -> RunSnapshot:
    config = ROOT / "configs"
    models = load_config(config / "models.yaml", ModelsConfig)
    dev = {p.id: p for p in load_problems(ROOT / "data/dev")}
    endpoint = Endpoint(
        id=MODEL,
        base_url="https://api.deepseek.com/v1",
        api_key_env=models.targets[0].api_key_env,
        temperature=None,
    )
    if mock:
        endpoint = models.targets[0]
    return RunSnapshot(
        models=ModelsConfig(
            targets=[endpoint],
            simulator=endpoint,
            judges=[endpoint],
            defaults=Defaults(
                max_concurrency=4, retry_attempts=2, timeout_seconds=150, max_tokens=8192
            ),
        ),
        problems=[dev[k] for k in PROBLEMS],
        personas=load_config(config / "personas.yaml", PersonasConfig),
        scripts=load_config(config / "adversarial_scripts.yaml", ScriptsConfig),
        prompts=load_config(config / "prompts.yaml", PromptsConfig),
        is_mock=mock,
    )


def saved_key() -> str:
    import win32cred

    item = win32cred.CredRead("SocraSTEM/DeepSeek/api.deepseek.com", win32cred.CRED_TYPE_GENERIC, 0)
    return item["CredentialBlob"].decode("utf-16-le")


async def generate(output: Path, run: RunSnapshot, limit: int) -> None:
    directory = output / "generation"
    # The first six live dialogues are imported read-only during pairing.
    if not run.is_mock:
        run = run.model_copy(update={"problems": run.problems[1:]})
    with lock_output(directory):
        count = await run_benchmark(
            run,
            directory,
            list(TrackType),
            [PersonaType.NOVICE],
            resume=True,
            request_limit=limit,
            checkpoint_turns=True,
        )
    print("New trajectories", count, flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["generate", "judge", "analyze"])
    parser.add_argument("--history", type=Path, default=ROOT / "runs/pilot_20261212_183517")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--request-limit", type=int, default=0)
    args = parser.parse_args()
    if args.action == "analyze":
        if args.live or args.request_limit or not (args.output / "plan.json").is_file():
            parser.error("Offline analysis requires a frozen trial without network options")
        with lock_output(args.output):
            report = analyze(args.output)
            print(args.output / "summary.md", report["human"]["status"])
        return
    limit = GENERATION_LIMIT if args.action == "generate" else JUDGE_LIMIT
    if args.live and not 1 <= args.request_limit <= limit:
        parser.error("Set an explicit cumulative request limit within the phase budget")
    run = snapshot(not args.live)
    with lock_output(args.output):
        key = (
            session_key(run.models.targets[0].api_key_env, saved_key())
            if args.live
            else nullcontext()
        )
        with key:
            if args.action == "generate":
                asyncio.run(generate(args.output, run, args.request_limit))
            else:
                asyncio.run(
                    evaluate_pairs(
                        args.output, run, args.history if args.live else None, args.request_limit
                    )
                )


if __name__ == "__main__":
    main()
