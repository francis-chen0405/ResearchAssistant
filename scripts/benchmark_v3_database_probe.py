"""Offline V3 database benchmark. All databases are generated in temporary directories.

Run: .venv/bin/python scripts/benchmark_v3_database_probe.py --samples 3
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import multiprocessing
import os
import platform
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "backend/src"))

from v3_benchmark_workload import (  # noqa: E402
    budget_cycle,
    make_active,
    poll_concurrently,
    write_concurrently,
)
from v3_database_probe import DatabaseProbe  # noqa: E402

from researchassistant.api.application_services.live_sources import read_live_sources  # noqa: E402
from researchassistant.api.live_service import LiveResearchController  # noqa: E402
from researchassistant.contracts.v3_run import V3Run  # noqa: E402
from researchassistant.storage.v3_transactions import read_checkpoint  # noqa: E402


def no_network(*args: Any, **kwargs: Any) -> None:
    raise AssertionError("network disabled")


def sample(operation: Callable[[], Any], count: int) -> dict[str, Any]:
    timings = []
    counts = []
    errors = []
    instrumented = []
    for _ in range(count):
        with DatabaseProbe() as probe:
            start = time.perf_counter_ns()
            try:
                operation()
            except Exception as exc:
                errors.append(
                    {
                        "type": type(exc).__name__,
                        "message": str(exc),
                        "elapsed_ms": (time.perf_counter_ns() - start) / 1_000_000,
                    }
                )
            else:
                timings.append((time.perf_counter_ns() - start) / 1_000_000)
            counts.append(dict(probe.counts))
            instrumented.append(dict(probe.timings_ns))
    values = sorted(timings)
    return {
        "samples": count,
        "successful_samples": len(values),
        "median_ms": statistics.median(values) if values else None,
        "p95_ms": values[math.ceil(0.95 * len(values)) - 1] if values else None,
        "counts": counts,
        "timings_ns": instrumented,
        "errors": errors,
    }


def measure_cell(
    path: Path, identity: V3Run, workers: int, visible: bool, samples: int
) -> dict[str, Any]:
    """Measure a disposable copy. Fixture construction is outside all timers."""
    with patch.object(socket.socket, "connect", no_network):
        first_read = sample(lambda: read_checkpoint(path, identity.run_id), 1)
        initial_depth = read_checkpoint(path, identity.run_id).live.revision
        controller = LiveResearchController(environment={})
        try:
            first = read_live_sources(str(path), identity.run_id, scope="all", limit=25)
            assert first is not None and not first.unchanged

            def source_page(known: str | None) -> None:
                page = read_live_sources(
                    str(path), identity.run_id, scope="all", limit=25, known=known
                )
                assert page is not None and page.unchanged == (known is not None)

            operations = {
                "checkpoint": lambda: read_checkpoint(path, identity.run_id),
                "status": lambda: controller.snapshot(path, identity.run_id),
                "source_changed": lambda: source_page(None),
                "source_unchanged": lambda: source_page(first.revision),
                "concurrent_reads": lambda: poll_concurrently(
                    path, identity, workers, visible
                ),
            }
            results = {
                name: sample(operation, samples)
                for name, operation in operations.items()
            }
            with DatabaseProbe() as probe:
                start = time.perf_counter_ns()
                try:
                    accounting = budget_cycle(path)
                    assert accounting == {"spent": "0.0005"}
                    error = None
                except Exception as exc:
                    accounting = None
                    error = f"{type(exc).__name__}: {exc}"
                elapsed = (time.perf_counter_ns() - start) / 1_000_000
            results["budget_cycle"] = {
                "elapsed_ms": elapsed,
                "accounting": accounting,
                "error": error,
                "counts": dict(probe.counts),
                "timings_ns": dict(probe.timings_ns),
            }
            with DatabaseProbe() as probe:
                start = time.perf_counter_ns()
                try:
                    outcome = write_concurrently(path, identity, workers, visible)
                    error = None
                except Exception as exc:
                    outcome = None
                    error = f"{type(exc).__name__}: {exc}"
                elapsed = (time.perf_counter_ns() - start) / 1_000_000
            results["concurrent_writes"] = {
                "elapsed_ms": elapsed,
                "outcome": outcome,
                "error": error,
                "counts": dict(probe.counts),
                "timings_ns": dict(probe.timings_ns),
            }
            state = read_checkpoint(path, identity.run_id)
            if results["concurrent_writes"]["error"] is None:
                assert state.live.revision == initial_depth + workers
            assert len(state.extractions) == 1
            wal = path.with_name(path.name + "-wal")
            return {
                "results": {"first_process_read": first_read, **results},
                "logical": {
                    "revision": state.live.revision,
                    "findings": sum(
                        len(item.finding_ids) for item in state.extractions
                    ),
                    "completed_sources": len(state.completed_sources),
                },
                "database_bytes": path.stat().st_size,
                "wal_bytes": wal.stat().st_size if wal.exists() else 0,
            }
        finally:
            controller.shutdown(timeout=10)


def child_measure(
    pipe: Any, path: Path, identity: V3Run, workers: int, visible: bool, samples: int
) -> None:
    try:
        pipe.send(
            {"measurement": measure_cell(path, identity, workers, visible, samples)}
        )
    except Exception as exc:
        pipe.send({"error": f"{type(exc).__name__}: {exc}"})
    finally:
        pipe.close()


def run_cell(
    path: Path, identity: V3Run, workers: int, visible: bool, samples: int, timeout: int
) -> dict[str, Any]:
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe(duplex=False)
    process = context.Process(
        target=child_measure, args=(child, path, identity, workers, visible, samples)
    )
    process.start()
    child.close()
    try:
        if not parent.poll(timeout):
            return {"error": "worker timeout"}
        try:
            return parent.recv()
        except EOFError:
            return {"error": "worker exited without a result"}
    finally:
        if process.is_alive():
            process.join(timeout=1)
        if process.is_alive():
            process.terminate()
        process.join()
        parent.close()


def build_identity() -> dict[str, Any]:
    revision = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
    ).strip()
    diff = subprocess.check_output(
        ["git", "diff", "--binary", "HEAD"], cwd=ROOT, stderr=subprocess.DEVNULL
    )
    untracked_hash = hashlib.sha256()
    untracked = subprocess.check_output(
        ["git", "ls-files", "--others", "--exclude-standard", "-z"], cwd=ROOT
    )
    for raw in untracked.split(b"\0"):
        if raw:
            path = ROOT / os.fsdecode(raw)
            if path.is_file():
                untracked_hash.update(
                    raw + b"\0" + hashlib.sha256(path.read_bytes()).digest()
                )
    return {
        "revision": revision,
        "tracked_diff_sha256": hashlib.sha256(diff).hexdigest(),
        "untracked_files_sha256": untracked_hash.hexdigest(),
        "environment": {
            "python": sys.version,
            "platform": platform.platform(),
            "cpu_count": os.cpu_count(),
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--depth", type=int, default=10)
    parser.add_argument("--history-mb", type=int, default=0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--workers", type=int, choices=(1, 3, 6, 10), default=1)
    parser.add_argument("--poll", action="store_true")
    parser.add_argument("--production-smoke", action="store_true")
    parser.add_argument("--matrix", choices=("quick", "extended"))
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--compare", nargs=2, metavar=("BASELINE", "CANDIDATE"))
    args = parser.parse_args()
    if args.compare:
        baseline, candidate = (
            json.loads(Path(name).read_text()) for name in args.compare
        )
        if baseline["parameters"] != candidate["parameters"]:
            parser.error("comparison requires identical workload parameters")
        ratios = {}
        singles = {}
        failures = {}
        for left, right in zip(baseline["results"], candidate["results"], strict=True):
            key = json.dumps(left["parameters"], sort_keys=True)
            if (
                left["parameters"] != right["parameters"]
                or left["parameters"] != baseline["parameters"]["cells"][len(ratios)]
            ):
                parser.error("cell parameters differ")
            issues = {}
            for arm, cell in (("baseline", left), ("candidate", right)):
                if cell.get("error") or not cell.get("measurement"):
                    issues[arm] = {"cell": cell.get("error") or "missing measurement"}
                    continue
                ops = cell["measurement"]["results"]
                for name, op in ops.items():
                    if op.get("error") or op.get("errors"):
                        issues.setdefault(arm, {})[name] = (
                            op.get("error") or op["errors"]
                        )
            if issues:
                failures[key] = issues
                ratios[key] = {}
                continue
            if left["measurement"]["logical"] != right["measurement"]["logical"]:
                parser.error("logical results differ")
            a = left.get("measurement", {}).get("results", {})
            b = right.get("measurement", {}).get("results", {})
            if (
                a.keys() != b.keys()
                or a["budget_cycle"]["accounting"] != b["budget_cycle"]["accounting"]
            ):
                parser.error("operations or spending differ")
            ratios[key] = {
                name: b[name]["median_ms"] / value["median_ms"]
                for name, value in a.items()
                if name in b
                and "median_ms" in value
                and "median_ms" in b[name]
                and b[name]["median_ms"] is not None
                and value["median_ms"]
                and not value.get("errors")
                and not b[name].get("errors")
            }
            singles[key] = {
                n: b[n]["elapsed_ms"] / a[n]["elapsed_ms"]
                for n in ("budget_cycle", "concurrent_writes")
            }
        if len(ratios) != len(baseline["parameters"]["cells"]) or not ratios:
            parser.error("incomplete comparison")
        if ("production_smoke" in baseline) != ("production_smoke" in candidate):
            parser.error("production smoke coverage differs")
        if "production_smoke" in baseline:
            singles["production_smoke"] = {
                k: candidate["production_smoke"][k] / v
                for k, v in baseline["production_smoke"].items()
                if k.endswith("_ms") and v and candidate["production_smoke"][k]
            }
        print(
            json.dumps(
                {
                    "median_ratios": ratios,
                    "single_sample_ratios": singles,
                    "failed_cells": failures,
                },
                indent=2,
                sort_keys=True,
            )
        )
        if failures:
            raise SystemExit(1)
        return
    if args.samples < 1 or args.depth < 6 or args.history_mb < 0 or args.timeout < 1:
        parser.error("invalid sample, depth, history or timeout")
    if args.matrix:
        # One-factor sweeps plus a combined stress case. Units are decimal MB.
        sizes = (0, 200) if args.matrix == "quick" else (0, 50, 200, 500, 1000)
        depths = (10, 100) if args.matrix == "quick" else (10, 100, 500, 1000)
        workers = (1, 3) if args.matrix == "quick" else (1, 3, 6, 10)
        cells = {(size, 10, 1, False) for size in sizes}
        cells.update((0, depth, 1, False) for depth in depths)
        cells.update(
            (0, 10, worker, visible) for worker in workers for visible in (False, True)
        )
        cells.add((sizes[-1], depths[-1], workers[-1], True))
    else:
        cells = {(args.history_mb, args.depth, args.workers, args.poll)}
    identity = build_identity()
    results = []
    logical_by_workload: dict[tuple[int, int], dict[str, Any]] = {}
    with (
        tempfile.TemporaryDirectory(prefix="v3-db-bench-") as directory,
        patch.object(socket.socket, "connect", no_network),
    ):
        root = Path(directory)
        base = root / "history.sqlite"
        history: dict[str, Any] = {}
        previous_size = 0
        for size, depth, workers, visible in sorted(cells):
            if size > previous_size:
                from v3_benchmark_history import build_history, extend_history

                if previous_size:
                    history = extend_history(
                        base, size * 1_000_000, args.seed, history["rows"]["runs"]
                    )
                else:
                    history = build_history(base, size * 1_000_000, seed=args.seed)
                previous_size = size
            path = root / "cell.sqlite"
            if size:
                shutil.copyfile(base, path)
            active = make_active(path, depth)
            cell = run_cell(path, active, workers, visible, args.samples, args.timeout)
            logical = cell.get("measurement", {}).get("logical")
            if logical is not None:
                logical = {
                    **logical,
                    "accounting": cell["measurement"]["results"]["budget_cycle"][
                        "accounting"
                    ],
                }
            if logical is not None:
                key = (depth, workers)
                if key in logical_by_workload and logical_by_workload[key] != logical:
                    cell["error"] = "Logical results differ across equivalent workloads"
                else:
                    logical_by_workload[key] = logical
            results.append(
                {
                    "parameters": {
                        "history_mb": size,
                        "seed": args.seed,
                        "depth": depth,
                        "workers": workers,
                        "poll": visible,
                        "samples": args.samples,
                    },
                    "history": history if size else {"seed": args.seed, "rows": {}},
                    **cell,
                }
            )
            for suffix in ("", "-wal", "-shm", ".mvp5.lock"):
                path.with_name(path.name + suffix).unlink(missing_ok=True)
    output = {
        "kind": "v3-database-benchmark",
        **identity,
        "parameters": {"cells": [r["parameters"] for r in results]},
        "cache": (
            "Each cell uses a fresh spawned process. Samples within it are warm. "
            "OS cache is uncontrolled."
        ),
        "results": results,
        "limitations": [
            "SQL counts are logical statements, not physical disk scans",
            "Instrumented timings include probe overhead",
            "Synthetic gaps do not represent the production event mix",
        ],
    }
    if args.production_smoke:
        from v3_benchmark_production import production_sample

        from v3_benchmark_history import offline_worker

        with offline_worker():
            output["production_smoke"] = production_sample()
    print(json.dumps(output, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
