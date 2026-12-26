"""Offline phase 01 history sweep, splitting worker startup from equal active work."""

from __future__ import annotations

import argparse
import json
import multiprocessing
import shutil
import statistics
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from time import perf_counter_ns
from typing import Any

from benchmark_v3_database_probe import (
    DatabaseProbe,
    LiveResearchController,
    build_identity,
    make_active,
    poll_concurrently,
    read_checkpoint,
    read_live_sources,
    write_concurrently,
)
from test_v3_budget import owner
from v3_benchmark_history import build_history, extend_history, offline_worker
from v3_benchmark_workload import exercise_budget

from researchassistant.contracts.v3_run import V3Run
from researchassistant.storage.database_lock import database_lock
from researchassistant.storage.v3_transactions import active_run


def _sample(path: Path, identity: V3Run) -> dict[str, Any]:
    phases: dict[str, Any] = {}
    with offline_worker(), DatabaseProbe() as probe:
        start = previous = perf_counter_ns()

        def record(name: str) -> None:
            nonlocal previous
            now = perf_counter_ns()
            phases[name] = {
                "ms": (now - previous) / 1e6,
                "counts": dict(probe.counts),
                "timings_ns": dict(probe.timings_ns),
            }
            previous = now
            probe.counts.clear()
            probe.timings_ns.clear()

        with database_lock(path), active_run(path, identity):
            record("startup")
            controller = LiveResearchController(environment={})
            try:
                run_id = identity.run_id
                initial = read_checkpoint(path, run_id)
                assert initial.live.revision == 10 and len(initial.extractions) == 1
                assert controller.snapshot(path, run_id).v3_metrics is not None
                page = read_live_sources(path, run_id, scope="all")
                assert not page.unchanged
                assert read_live_sources(path, run_id, scope="all", known=page.revision).unchanged
                assert poll_concurrently(path, identity, 1, False)["revision"] == 10
                record("reads")
                outcome = write_concurrently(path, identity, 1, False)
                assert outcome["revision"] == 11
                record("writes")
            finally:
                controller.shutdown(timeout=10)
        record("shutdown")
        with owner(path) as budget:
            record("budget_startup")
            accounting = exercise_budget(budget)
            assert accounting == {"spent": "0.0005"}
            record("budget")
        record("budget_shutdown")
        elapsed = (previous - start) / 1e6
    routine = [phases[key] for key in ("reads", "writes", "budget")]
    for phase in routine:
        assert not any(
            phase["counts"].get(k)
            for k in ("quick_checks", "foreign_key_checks", "forecast_history_scans")
        )
    for name, scans in (("startup", 1), ("budget_startup", 2)):
        counts = phases[name]["counts"]
        assert counts["quick_checks"] == counts["foreign_key_checks"] == scans
        assert counts["forecast_history_scans"] == 1
    assert phases["writes"]["counts"]["write_lock_attempts"] == 1
    assert phases["budget"]["counts"]["write_lock_attempts"] == 4
    return {
        "phases": phases,
        "startup_ms": phases["startup"]["ms"] + phases["budget_startup"]["ms"],
        "active_ms": sum(phase["ms"] for phase in routine),
        "total_ms": elapsed,
        "hold_ms": sum(phase["timings_ns"].get("write_lock_hold", 0) for phase in routine) / 1e6,
        "wait_ms": sum(phase["timings_ns"].get("write_lock_wait", 0) for phase in routine) / 1e6,
        "logical": {
            "revision": outcome["revision"],
            "sources": page.total,
            "findings": sum(len(item.finding_ids) for item in initial.extractions),
            **accounting,
        },
    }


def measure(root: Path, base: Path | None, samples: int) -> dict[str, Any]:
    fixture = root / "fixture.db"
    if base is not None:
        shutil.copyfile(base, fixture)
    identity = make_active(fixture, 10)
    rows = []
    with ProcessPoolExecutor(
        max_workers=1, mp_context=multiprocessing.get_context("spawn")
    ) as pool:
        for index in range(samples):
            path = root / f"sample-{index}.db"
            shutil.copyfile(fixture, path)
            rows.append(pool.submit(_sample, path, identity).result(timeout=600))
            path.unlink()
    fixture.unlink()
    assert all(r["logical"] == rows[0]["logical"] for r in rows)
    return {
        "samples": rows,
        "median": {
            key: statistics.median(row[key] for row in rows)
            for key in ("startup_ms", "active_ms", "total_ms", "hold_ms", "wait_ms")
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=5)
    args = parser.parse_args()
    if args.samples < 1:
        parser.error("positive sample count required")
    results = {}
    with (
        tempfile.TemporaryDirectory(prefix="v3-active-") as directory,
        offline_worker(),
    ):
        root = Path(directory)
        base = root / "history.db"
        history: dict[str, Any] = {}
        for size in (0, 50, 200, 500, 1000):
            if size:
                history = (
                    extend_history(base, size * 1_000_000, 42, history["rows"]["runs"])
                    if history
                    else build_history(base, size * 1_000_000)
                )
            results[size] = {
                "history": history,
                **measure(root, base if size else None, args.samples),
            }
            assert results[size]["samples"][0]["logical"] == results[0]["samples"][0]["logical"]
            print(size, results[size]["median"], file=sys.stderr, flush=True)
    print(json.dumps({**build_identity(), "results": results}, indent=2))


if __name__ == "__main__":
    main()
