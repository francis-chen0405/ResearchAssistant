"""Small deterministic checks for the optional V3 workload helpers."""

from pathlib import Path

from v3_benchmark_workload import budget_cycle, make_active, poll_concurrently, write_concurrently


def test_workload_depth_and_polling(tmp_path: Path) -> None:
    path = tmp_path / "active.sqlite"
    identity = make_active(path, 10)
    result = poll_concurrently(path, identity, 3, True)
    assert result["revision"] == 10


def test_workload_budget(tmp_path: Path) -> None:
    assert budget_cycle(tmp_path / "budget.sqlite") == {"spent": "0.0005"}


def test_concurrent_writers(tmp_path: Path) -> None:
    path = tmp_path / "writers.sqlite"
    identity = make_active(path, 10)
    result = write_concurrently(path, identity, 3, True)
    assert result["revision"] == 13
    assert result["polls"] >= 1
