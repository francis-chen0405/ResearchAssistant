"""Differential checks for worker-owned journal and live evidence."""

from pathlib import Path
from unittest.mock import patch

import pytest
from test_v3_handoffs import NOW
from test_v3_restart import prepare
from v3_benchmark_workload import write_concurrently
from v3_database_probe import DatabaseProbe

from researchassistant.api.application_services.live_sources import read_live_sources
from researchassistant.contracts.v3_actions import Gap
from researchassistant.storage import v3_projection
from researchassistant.storage import v3_transactions as journal
from researchassistant.storage.database_lock import database_lock


def test_warm_reads_and_writes(tmp_path: Path) -> None:
    path = tmp_path / "active.db"
    identity, _, _ = prepare(path)
    rid = identity.run_id
    with database_lock(path), journal.active_run(path, identity):
        before = journal.read_checkpoint(path, rid)
        with (
            DatabaseProbe() as probe,
            patch.object(v3_projection, "validated", wraps=v3_projection.validated) as rank,
        ):
            page = read_live_sources(path, rid)
            assert read_live_sources(path, rid, known=page.revision).unchanged
            assert rank.call_count == 1
            write_concurrently(path, identity, 3, False)
            after = journal.read_checkpoint(path, rid)
            assert not read_live_sources(path, rid, known=page.revision).unchanged
            assert rank.call_count == 2
            assert probe.counts["replays"] == 0
            assert probe.counts["publish_Gap"] == 3
        assert after.live.revision == before.live.revision + 3
    assert journal.read_checkpoint(path, rid) == after


def test_rollback_discards_tentative_replay(tmp_path: Path) -> None:
    path = tmp_path / "rollback.db"
    identity, _, _ = prepare(path)
    with database_lock(path), journal.active_run(path, identity):
        before = journal.read_checkpoint(path, identity.run_id)
        template = before.history.gaps[0]
        gap = Gap(
            run=identity.ref,
            direction=template.direction,
            dimension=template.dimension,
            unsupported_component="rollback example",
        )
        with (
            pytest.raises(RuntimeError, match="abort"),
            journal.budget_transaction(path, identity) as (tx, replay),
        ):
            assert journal.publish(tx, replay, gap, NOW).inserted
            raise RuntimeError("abort")
        assert journal.read_checkpoint(path, identity.run_id) == before
        assert journal.append(path, identity, gap, NOW).inserted
        assert not journal.append(path, identity, gap, NOW).inserted
        after = journal.read_checkpoint(path, identity.run_id)
    assert journal.read_checkpoint(path, identity.run_id) == after
