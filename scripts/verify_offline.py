"""Run the repository's offline acceptance checks with the active Python environment."""

import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp

ROOT = Path(__file__).resolve().parents[1]


def run(*args: str) -> None:
    print(f"> python {subprocess.list2cmdline(args)}", flush=True)
    subprocess.run([sys.executable, *args], cwd=ROOT, check=True)


def main() -> int:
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
        output = mkdtemp(prefix="verify_mock_", dir=runs)
        run(
            *cli, "run",
            "--config", "configs/models.yaml",
            "--dataset", "data/dev",
            "--mock", "--output", output,
        )
        run(*cli, "judge", "--input", output, "--mock")
        run(*cli, "report", "--input", output, "--format", "markdown,html")
    except subprocess.CalledProcessError as exc:
        return exc.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
