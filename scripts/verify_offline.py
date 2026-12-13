"""Run the repository's offline acceptance checks with the active Python environment."""

import argparse
import shlex
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp

ROOT = Path(__file__).resolve().parents[1]


def run(*args: str) -> None:
    print(f"> python {shlex.join(args)}", flush=True)
    subprocess.run([sys.executable, *args], cwd=ROOT, check=True)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Mock output directory (default: runs/verify_mock_*)")
    parser.add_argument(
        "--cleanup", action="store_true", help="Remove newly created Mock output after success."
    )
    args = parser.parse_args(argv)
    requested_output = args.output.resolve() if args.output is not None else None

    if sys.platform == "win32":
        print("Checking Windows asyncio startup (5s)...", flush=True)
        # The watchdog lives in the interpreter that opens the socket. A timeout
        # also ends that interpreter when sys.executable is a Windows venv launcher.
        probe = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import asyncio, faulthandler\n"
                    "faulthandler.dump_traceback_later(5, exit=True)\n"
                    "asyncio.new_event_loop().close()\n"
                    "faulthandler.cancel_dump_traceback_later()"
                ),
            ],
            cwd=ROOT,
            check=False,
        )
        if probe.returncode:
            print(
                "Windows asyncio startup failed. Check the traceback above. "
                "If socketpair is blocked in accept(), run offline verification "
                "in an environment that permits local loopback.",
                file=sys.stderr,
            )
            return probe.returncode

    cli = ("-m", "socrastem.cli")
    runs = ROOT / "runs"
    try:
        run("scripts/validate_dataset.py", "data/dev", "--fail-on-duplicates")
        run(*cli, "validate", "data/dev", "--fail-on-duplicates")
        run("-m", "ruff", "check", "src", "tests", "scripts")
        runs.mkdir(exist_ok=True)
        with TemporaryDirectory(prefix="pytest_verify_", dir=runs) as temp:
            run("-m", "pytest", "--cov=socrastem", "--cov-report=term-missing", "--basetemp", temp)
        if requested_output is None:
            output = Path(mkdtemp(prefix="verify_mock_", dir=runs)).resolve()
            created_output = True
        else:
            output = requested_output
            try:
                output.mkdir(parents=True)
                created_output = True
            except FileExistsError:
                if not output.is_dir():
                    raise
                created_output = False
        output_arg = str(output)
        run(
            *cli, "run",
            "--config", "configs/models.yaml",
            "--dataset", "data/dev",
            "--mock", "--output", output_arg,
        )
        run(*cli, "judge", "--input", output_arg, "--mock")
        run(*cli, "report", "--input", output_arg, "--format", "markdown,html")
        if args.cleanup and created_output:
            if output.resolve() != output:
                raise OSError(f"Mock output location changed: {output}")
            shutil.rmtree(output)
            print(f"Removed Mock output {output}")
        elif args.cleanup:
            print(f"Kept pre-existing Mock output directory {output}")
    except subprocess.CalledProcessError as exc:
        return exc.returncode
    except OSError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
