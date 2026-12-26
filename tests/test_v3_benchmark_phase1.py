"""Deterministic safety and integration checks for the offline benchmark."""

from pathlib import Path
from unittest.mock import patch

import pytest
from v3_benchmark_workload import budget_cycle, make_active
from v3_database_probe import DatabaseProbe

from researchassistant.storage.store import init_db
from researchassistant.storage.v3_transactions import read_checkpoint
from scripts import benchmark_v3_database_probe as benchmark
from scripts.v3_benchmark_history import build_history


def test_history_refuses_existing_database(tmp_path: Path) -> None:
    path = tmp_path / "existing.sqlite"
    init_db(str(path))
    before = path.read_bytes()
    with pytest.raises(ValueError, match="new path"):
        build_history(path, 1)
    assert path.read_bytes() == before


def test_active_workload_on_initialized_history_database(tmp_path: Path) -> None:
    path = tmp_path / "history.sqlite"
    init_db(str(path))
    with patch("socket.socket.connect", side_effect=AssertionError("network disabled")):
        identity = make_active(path, 10)
        with DatabaseProbe() as probe:
            state = read_checkpoint(path, identity.run_id)
        accounting = budget_cycle(path)
    assert state.live.revision == 10
    assert probe.counts["quick_checks"] == 1
    assert probe.counts["events_replayed"] == 10
    assert accounting == {"spent": "0.0005"}


@pytest.mark.parametrize(
    "cell,failed",
    [
        ({"error": "timeout"}, True),
        ({"measurement": {"results": {"checkpoint": {"errors": ["failure"]}}}}, True),
        ({"measurement": {"results": {"budget_cycle": {"error": "failure"}}}}, True),
        ({"measurement": {"results": {"checkpoint": {"errors": []}}}}, False),
    ],
)
def test_benchmark_exit_status(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], cell: dict, failed: bool
) -> None:
    import json
    import sys

    monkeypatch.setattr(sys, "argv", ["benchmark"])
    monkeypatch.setattr(benchmark, "build_identity", lambda: {})
    monkeypatch.setattr(benchmark, "make_active", lambda *_: None)
    monkeypatch.setattr(benchmark, "run_cell", lambda *_: cell)
    if failed:
        with pytest.raises(SystemExit) as exc:
            benchmark.main()
        assert exc.value.code == 1
    else:
        benchmark.main()
    assert json.loads(capsys.readouterr().out)["results"][0].items() >= cell.items()
