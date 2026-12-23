"""Build disposable, released V3 history through the offline coordinator."""

from __future__ import annotations

import socket
import sqlite3
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import NAMESPACE_URL, uuid5

import httpx
from test_v3_coordinator import admit, next_round, session

from researchassistant.contracts import v3_actions
from researchassistant.evidence import study_lineage, v3_passages, v3_quotes
from researchassistant.storage.v3_transactions import read_checkpoint

_TABLES = (
    "runs",
    "v3_runs",
    "v3_journal",
    "v3_assignments",
    "v3_findings",
    "v3_quotes",
    "v3_completions",
    "v3_releases",
)


def _deny_network(*args: object, **kwargs: object) -> None:
    raise RuntimeError("network disabled during synthetic history generation")


@contextmanager
def offline_worker() -> Iterator[None]:
    """Block socket access inside each spawned worker process."""
    with (
        patch.object(socket.socket, "connect", _deny_network),
        patch.object(socket.socket, "connect_ex", _deny_network),
        patch.object(socket, "getaddrinfo", _deny_network),
    ):
        yield


def _build_part(task: tuple[str, int, int]) -> tuple[str, str]:
    """Produce one fully published run in an independent database."""
    filename, seed, index = task
    part = Path(filename)
    original = httpx.MockTransport.handle_request
    original_passages = v3_actions.mapped_passages

    @lru_cache(maxsize=8)
    def passages_json(snapshot_json: str, subdivide: bool) -> tuple[object, ...]:
        snapshot = v3_actions.MappedSnapshot.model_validate_json(snapshot_json)
        return original_passages(snapshot, subdivide=subdivide)

    def cached_passages(
        snapshot: object, *, subdivide: bool = False
    ) -> tuple[object, ...]:
        return passages_json(snapshot.model_dump_json(), subdivide)

    def transport(self: httpx.MockTransport, request: httpx.Request) -> httpx.Response:
        response = original(self, request)
        if response.headers.get("content-type", "").startswith("text/html"):
            # Structured observations extend the actual captured report.
            extra = "".join(
                f"<p>Site {i % 19} observation {index}-{i}: cohort {i % 7} recorded "
                + ", ".join(
                    f"{i * 70 + j + index} cases in district {j}" for j in range(10)
                )
                + " during follow-up.</p>"
                for i in range(400)
            )
            return httpx.Response(
                response.status_code,
                headers={"content-type": "text/html"},
                text=response.text + extra,
                request=request,
            )
        return response

    rid = uuid5(NAMESPACE_URL, f"ra-benchmark/{seed}/{index}")
    with (
        offline_worker(),
        patch.object(httpx.MockTransport, "handle_request", transport),
        patch.object(v3_actions, "mapped_passages", cached_passages),
        patch.object(v3_passages, "mapped_passages", cached_passages),
        patch.object(v3_quotes, "mapped_passages", cached_passages),
        patch.object(
            study_lineage,
            "_reported_sample_signature",
            lru_cache(maxsize=8)(study_lineage._reported_sample_signature),
        ),
    ):
        with session(part, rid) as (owner, _):
            admit(owner, next_round(owner, 1))
            owner.stop("capacity", "Synthetic history completed")
            owner.reconcile()
            assert owner.release().publication is not None
    return filename, str(rid)


def build_history(path: Path, target_bytes: int, seed: int = 42) -> dict[str, object]:
    """Create a new database with independent, fully published synthetic runs."""
    if path.exists() or target_bytes < 0:
        raise ValueError("a new path and nonnegative target are required")
    from researchassistant.storage.store import init_db

    init_db(str(path))
    return extend_history(path, target_bytes, seed, 0)


def extend_history(
    path: Path, target_bytes: int, seed: int, start: int
) -> dict[str, object]:
    """Grow only the private fixture created by build_history in this invocation."""
    owners = []
    with (
        sqlite3.connect(path) as destination,
        TemporaryDirectory(prefix="v3-parts-", dir=path.parent) as directory,
        ProcessPoolExecutor(max_workers=4) as pool,
    ):
        destination.execute("PRAGMA foreign_keys=ON")
        assert destination.execute("SELECT count(*) FROM runs").fetchone()[0] == start
        page_size = destination.execute("PRAGMA page_size").fetchone()[0]
        while (
            destination.execute("PRAGMA page_count").fetchone()[0] * page_size
            < target_bytes
        ):
            index = start + len(owners)
            tasks = [
                (str(Path(directory) / f"{index + i}.db"), seed, index + i)
                for i in range(4)
            ]
            for filename, rid in pool.map(_build_part, tasks):
                destination.execute("ATTACH DATABASE ? AS part", (filename,))
                for table in _TABLES:
                    destination.execute(
                        f"INSERT INTO main.{table} SELECT * FROM part.{table}"
                    )
                destination.commit()
                destination.execute("DETACH DATABASE part")
                Path(filename).unlink()
                owners.append(rid)
        counts = {
            table: destination.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in _TABLES
        }
    destination.close()
    if owners:
        from uuid import UUID

        for rid in (owners[0], owners[-1]):
            checkpoint = read_checkpoint(path, UUID(rid))
            assert (
                checkpoint.release
                and checkpoint.release.publication
                and checkpoint.completed_sources
            )
    wal = path.with_name(path.name + "-wal")
    return {
        "seed": seed,
        "target_bytes": target_bytes,
        "database_bytes": path.stat().st_size,
        "wal_bytes": wal.stat().st_size if wal.exists() else 0,
        "rows": counts,
    }
