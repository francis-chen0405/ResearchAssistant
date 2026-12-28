"""Launch one explicitly authorized, isolated V3 research run."""

from __future__ import annotations

import argparse
import getpass
import os
import shlex
import subprocess
import sys
import time
import warnings
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
KEYS = ("LUNA_API_KEY", "EXA_API_KEY", "OPENALEX_API_KEY")
SYSTEM_ENV = ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "SystemRoot", "WINDIR")


def run_command(claim: str, directory: Path, run_id: str) -> list[str]:
    return [
        sys.executable,
        "-m",
        "researchassistant.runtime.cli",
        "run",
        claim,
        "--db-path",
        str(directory / "research.sqlite3"),
        "--run-id",
        run_id,
        "--max-tokens",
        "1000000",
        "--max-cost-usd",
        "0.20",
        "--max-llm-calls",
        "160",
        "--text-provider",
        "exa",
        "--text-provider",
        "openalex",
        "--sources-per-direction",
        "5",
        "--metadata-depth",
        "20",
        "--no-seed-expansion",
        "--firecrawl-max-cost-usd",
        "0",
    ]


def child_environment() -> dict[str, str]:
    # Exclude unrelated keys and paid content permissions from the child.
    return {name: os.environ[name] for name in (*SYSTEM_ENV, *KEYS) if os.environ.get(name)}


def credentials(environment: dict[str, str]) -> None:
    for name in KEYS:
        if not environment.get(name, "").strip():
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                value = getpass.getpass(f"{name}: ").strip()
            if not value:
                raise ValueError(f"{name} is required.")
            environment[name] = value


def write_details(directory: Path, run_id: str) -> None:
    database = directory / "research.sqlite3"
    prefix = [sys.executable, "-m", "researchassistant.runtime.cli"]
    commands = [
        prefix + ["inspect-run", str(database), run_id],
        prefix + ["cancel-run", str(database), run_id],
        prefix
        + [
            "export-brief",
            str(database),
            run_id,
            str(directory / "brief.md"),
            "--format",
            "markdown",
        ],
    ]
    details = f"Run ID: {run_id}\nDatabase: {database}\n\n"
    for label, command in zip(
        ("Inspect", "Cancel cooperatively", "Export released brief"),
        commands,
        strict=True,
    ):
        details += f"{label}\n{shlex.join(command)}\n\n"
    (directory / "details.txt").write_text(details)


def run_live(command: list[str], directory: Path, environment: dict[str, str]) -> int:
    from researchassistant.api.service_manager import (
        WigoloLaunchConfig,
        WigoloServiceManager,
        default_wigolo_launch,
    )

    launch = default_wigolo_launch()
    if launch.command[0] == "npx":
        raise RuntimeError(
            "Locked checkout Wigolo is missing. Install desktop/acquisition dependencies."
        )
    launch = WigoloLaunchConfig(**{**launch.model_dump(), "data_dir": directory / "acquisition"})
    system_environment = {key: value for key, value in environment.items() if key in SYSTEM_ENV}
    manager = WigoloServiceManager(launch=launch, base_environment=system_environment)
    diagnostic = manager.probe()
    started = False
    try:
        if not diagnostic.wigolo_ready:
            if diagnostic.state == "wrong_service":
                raise RuntimeError("Port 8000 belongs to another service.")
            started = True
            manager.start()
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                diagnostic = manager.probe()
                if diagnostic.wigolo_ready:
                    break
                if diagnostic.state in {"wrong_service", "launch_failed", "exited"}:
                    raise RuntimeError("Wigolo could not start on port 8000.")
                time.sleep(1)
            else:
                raise RuntimeError("Wigolo did not become ready within 120 seconds.")
        else:
            print("Reusing the verified Wigolo service.", flush=True)
        return subprocess.run(command, cwd=ROOT, env=environment, check=False).returncode
    finally:
        if started:
            manager.stop()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("claim", help="Public, non-sensitive claim to research")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the command without network access",
    )
    mode.add_argument("--live", action="store_true", help="Authorize one paid research run")
    args = parser.parse_args(argv)
    run_id = str(uuid4())
    directory = ROOT / ".researchassistant" / "controlled-runs" / run_id
    command = run_command(args.claim, directory, run_id)
    if args.dry_run:
        print(shlex.join(command))
        print("Dry run only. No credentials, files, services or network were used.")
        return 0
    environment = child_environment()
    try:
        credentials(environment)
        environment["WIGOLO_BASE_URL"] = "http://127.0.0.1:8000"
        previous_umask = os.umask(0o077)
        try:
            directory.mkdir(parents=True, mode=0o700, exist_ok=False)
            write_details(directory, run_id)
            print(f"Run details: {directory / 'details.txt'}", flush=True)
            return run_live(command, directory, environment)
        finally:
            os.umask(previous_umask)
    except (ValueError, RuntimeError, OSError, getpass.GetPassWarning) as exc:
        print(f"Launcher stopped: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print(
            "Interrupted. Inspect the saved run before starting another.",
            file=sys.stderr,
        )
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
