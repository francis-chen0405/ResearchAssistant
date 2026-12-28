"""Production V3 CLI through real adapters and deterministic offline transports."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from researchassistant.runtime.cli import CLIExitCode
from researchassistant.storage.v3_transactions import read_checkpoint

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / "tests/v3_cli_subprocess_driver.py"
SECRET = "v3-offline-secret"


def environment(path: Path, run_id: UUID, scenario: str) -> dict[str, str]:
    return {
        **{
            key: value
            for key, value in os.environ.items()
            if not key.endswith("_API_KEY")
            and not key.startswith(("MIMO_", "LUNA_", "EXA_", "OPENALEX_", "FIRECRAWL_"))
        },
        "LUNA_API_KEY": SECRET,
        "EXA_API_KEY": "v3-offline-exa",
        "V3_CLI_SCENARIO": scenario,
        "V3_CLI_DB": str(path),
        "V3_CLI_RUN_ID": str(run_id),
        "V3_CLI_MARKER": str(path.with_suffix(".active")),
    }


def command(path: Path, run_id: UUID) -> list[str]:
    return [
        sys.executable,
        str(DRIVER),
        "run",
        "Exact Claim",
        "--db-path",
        str(path),
        "--run-id",
        str(run_id),
        "--max-tokens",
        "500000",
        "--metadata-depth",
        "10",
        "--no-seed-expansion",
        "--no-semantic-retrieval",
        "--text-provider",
        "exa",
    ]


@pytest.mark.slow
@pytest.mark.parametrize(
    ("scenario", "status", "exit_code"),
    [
        ("released", "released", CLIExitCode.RELEASED),
        ("blocked", "blocked", CLIExitCode.BLOCKED),
        ("failed", "failed", CLIExitCode.FAILED),
    ],
)
def test_v3_cli_offline_terminal_outcomes(
    tmp_path: Path, scenario: str, status: str, exit_code: CLIExitCode
) -> None:
    path, run_id = tmp_path / "v3.sqlite3", uuid4()
    result = subprocess.run(
        command(path, run_id),
        cwd=ROOT,
        env=environment(path, run_id, scenario),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == exit_code, result.stdout + result.stderr
    expected_status = "completed" if scenario == "released" else status
    assert f"status: {expected_status}" in result.stdout
    assert SECRET not in result.stdout + result.stderr
    assert SECRET.encode() not in path.read_bytes()
    if scenario == "released":
        assert "rendered hash:" in result.stdout
        assert "released: yes" in result.stdout
    else:
        assert "rendered hash:" not in result.stdout


@pytest.mark.slow
def test_v3_cli_cross_process_cancellation(tmp_path: Path) -> None:
    path, run_id = tmp_path / "cancel.sqlite3", uuid4()
    process = subprocess.Popen(
        command(path, run_id),
        cwd=ROOT,
        env=environment(path, run_id, "cancel"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 40
        marker = path.with_suffix(".active")
        while not marker.exists() and time.monotonic() < deadline:
            if process.poll() is not None:
                stdout, stderr = process.communicate()
                pytest.fail(f"run exited before provider dispatch: {stdout}\n{stderr}")
            time.sleep(0.05)
        assert marker.exists(), "provider dispatch did not start"
        cancelled = subprocess.run(
            [
                sys.executable,
                str(ROOT / "backend/src/cli.py"),
                "cancel-run",
                str(path),
                str(run_id),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        stdout, stderr = process.communicate(timeout=30)
    finally:
        if process.poll() is None:
            process.kill()
        process.communicate()
    assert cancelled.returncode == CLIExitCode.RELEASED, cancelled.stderr
    assert process.returncode == CLIExitCode.CANCELLED, stdout + stderr
    assert "status: cancelled" in stdout
    assert SECRET not in stdout + stderr


@pytest.mark.slow
def test_v3_cli_resumes_interrupted_run_and_rejects_completed_resume(tmp_path: Path) -> None:
    path, run_id = tmp_path / "resume.sqlite3", uuid4()
    interrupted = subprocess.run(
        command(path, run_id),
        cwd=ROOT,
        env=environment(path, run_id, "interrupt"),
        capture_output=True,
        text=True,
        timeout=120,  # Includes instrumented CLI startup under concurrent coverage.
        check=False,
    )
    assert interrupted.returncode == CLIExitCode.FAILED, interrupted.stderr
    checkpoint = read_checkpoint(path, run_id)
    assert checkpoint.identity.raw_claim == "Exact Claim"
    assert not checkpoint.budget.starts
    resumed = subprocess.run(
        command(path, run_id),
        cwd=ROOT,
        env=environment(path, run_id, "released"),
        capture_output=True,
        text=True,
        timeout=120,  # Includes instrumented CLI startup under concurrent coverage.
        check=False,
    )
    assert resumed.returncode == CLIExitCode.RELEASED, resumed.stdout + resumed.stderr
    completed = read_checkpoint(path, run_id)
    assert completed.release is not None
    retry = subprocess.run(
        command(path, run_id),
        cwd=ROOT,
        env=environment(path, run_id, "released"),
        capture_output=True,
        text=True,
        timeout=120,  # Includes instrumented CLI startup under concurrent coverage.
        check=False,
    )
    assert retry.returncode == CLIExitCode.CONFIGURATION_ERROR
    assert read_checkpoint(path, run_id) == completed


@pytest.mark.parametrize("option,value", [("--max-tokens", "100"), ("--max-cost-usd", "0.000001")])
def test_v3_cli_rejects_insufficient_budget_before_transport(
    tmp_path: Path, option: str, value: str
) -> None:
    path, run_id = tmp_path / "budget.sqlite3", uuid4()
    args = command(path, run_id)
    if option in args:
        args[args.index(option) + 1] = value
    else:
        args.extend([option, value])
    result = subprocess.run(
        args,
        cwd=ROOT,
        env=environment(path, run_id, "released"),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == CLIExitCode.CONFIGURATION_ERROR
    expected = "token limit" if option == "--max-tokens" else "model budget"
    assert expected in result.stderr
    assert not path.exists()


def test_v3_cli_paid_fallback_requires_configuration(tmp_path: Path) -> None:
    path, run_id = tmp_path / "missing-key.sqlite3", uuid4()
    result = subprocess.run(
        [*command(path, run_id), "--firecrawl-max-cost-usd", "0.01"],
        cwd=ROOT,
        env=environment(path, run_id, "released"),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == CLIExitCode.CONFIGURATION_ERROR
    assert "Firecrawl requires a saved API key" in result.stderr
    assert not path.exists()
