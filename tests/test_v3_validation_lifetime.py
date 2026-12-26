"""Offline regression checks for active V3 database validation boundaries."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import pytest
from test_v3_handoffs import NOW
from test_v3_restart import prepare

from researchassistant.contracts.v3_common import IncompatibleRun
from researchassistant.storage.database_lock import database_lock
from researchassistant.storage.store import DatabaseCompatibilityError
from researchassistant.storage.v3_transactions import active_run, append, read_checkpoint


def test_same_path_replacement_is_not_trusted(tmp_path: Path) -> None:
    path = tmp_path / "run.sqlite"
    identity, _, _ = prepare(path)
    replacement = tmp_path / "replacement.sqlite"
    replacement.write_bytes(b"not a sqlite database")
    with database_lock(path), active_run(path, identity):
        replacement.replace(path)
        with pytest.raises(IncompatibleRun):
            read_checkpoint(path, identity.run_id)


def test_external_wal_edit_is_detected(tmp_path: Path) -> None:
    path = tmp_path / "run.sqlite"
    identity, _, _ = prepare(path)
    with sqlite3.connect(path) as external:
        external.execute("PRAGMA journal_mode=WAL")
        with database_lock(path), active_run(path, identity):
            external.execute(
                "UPDATE runs SET status='running' WHERE run_id=?", (str(identity.run_id),)
            )
            external.commit()
            with pytest.raises(IncompatibleRun):
                read_checkpoint(path, identity.run_id)


def test_wrong_run_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "run.sqlite"
    identity, _, _ = prepare(path)
    with database_lock(path), active_run(path, identity):
        with pytest.raises(IncompatibleRun):
            read_checkpoint(path, uuid4())


def test_concurrent_reads_and_idempotent_writes(tmp_path: Path) -> None:
    path = tmp_path / "run.sqlite"
    identity, assignment, _ = prepare(path)
    with database_lock(path), active_run(path, identity):
        expected = read_checkpoint(path, identity.run_id)

        def read_or_write(index: int) -> bool:
            if index % 2:
                return append(path, identity, assignment, NOW).inserted
            return read_checkpoint(path, identity.run_id) == expected

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(read_or_write, range(8)))
        assert results == [True, False] * 4


def test_scope_exception_releases_ownership(tmp_path: Path) -> None:
    path = tmp_path / "run.sqlite"
    identity, _, _ = prepare(path)
    with pytest.raises(RuntimeError, match="interrupt"):
        with database_lock(path), active_run(path, identity):
            raise RuntimeError("interrupt")
    with database_lock(path), active_run(path, identity):
        assert read_checkpoint(path, identity.run_id).identity == identity


def test_malformed_schema_cannot_start_lifetime(tmp_path: Path) -> None:
    path = tmp_path / "run.sqlite"
    identity, _, _ = prepare(path)
    with sqlite3.connect(path) as connection:
        connection.execute("DROP TRIGGER v2_artifacts_immutable_update")
    with database_lock(path), pytest.raises((DatabaseCompatibilityError, sqlite3.DatabaseError)):
        with active_run(path, identity):
            pass


def test_only_owned_operations_reuse_validation(tmp_path: Path) -> None:
    from v3_database_probe import DatabaseProbe

    from researchassistant.api.application_services.live_sources import read_live_sources
    from researchassistant.api.live_service import LiveResearchController
    from researchassistant.storage.store import open_read_only_store

    path = tmp_path / "run.sqlite"
    identity, assignment, _ = prepare(path)
    run_id = identity.run_id
    with pytest.raises(IncompatibleRun), active_run(path, identity):
        pytest.fail("missing process lock")
    controller = LiveResearchController(environment={})
    try:
        with DatabaseProbe() as probe:
            with database_lock(path), active_run(path, identity):
                assert probe.counts["quick_checks"] == 1
                assert read_checkpoint(path, run_id).identity == identity
                assert not append(path, identity, assignment, NOW).inserted
                assert controller.snapshot(path, run_id).v3_metrics
                page = read_live_sources(path, run_id, scope="all")
                assert read_live_sources(path, run_id, scope="all", known=page.revision).unchanged
                assert probe.counts["quick_checks"] == probe.counts["foreign_key_checks"] == 1
                with open_read_only_store(path) as public:
                    assert public.read_run(run_id).run_id == run_id
                assert probe.counts["quick_checks"] == 2
            read_checkpoint(path, run_id)
            assert probe.counts["quick_checks"] == 3
    finally:
        controller.shutdown(timeout=10)


@pytest.mark.parametrize("change", ["schema", "lock"])
def test_changed_authority_blocks_next_write(tmp_path: Path, change: str) -> None:
    path = tmp_path / "run.sqlite"
    identity, assignment, _ = prepare(path)
    with database_lock(path), active_run(path, identity):
        if change == "schema":
            with sqlite3.connect(path) as db:
                db.execute("DROP TRIGGER v3_journal_immutable_update")
        else:
            replacement = tmp_path / "new.lock"
            replacement.touch()
            replacement.replace(path.with_name(path.name + ".mvp5.lock"))
        with pytest.raises(IncompatibleRun):
            append(path, identity, assignment, NOW)
        with pytest.raises(IncompatibleRun):
            read_checkpoint(path, identity.run_id)


def test_interrupted_startup_does_not_register_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from researchassistant.storage import store_schema, v3_worker

    path = tmp_path / "run.sqlite"
    identity, _, _ = prepare(path)

    def interrupt(conn: sqlite3.Connection, *, allow_pending: bool) -> int:
        assert not allow_pending and conn.in_transaction
        raise KeyboardInterrupt

    with database_lock(path):
        with monkeypatch.context() as patch:
            patch.setattr(store_schema, "validate_recorded_database", interrupt)
            with pytest.raises(KeyboardInterrupt), active_run(path, identity):
                pytest.fail("interrupted validation admitted work")
        assert v3_worker.lookup(path, identity.run_id) is None
        with active_run(path, identity):
            assert read_checkpoint(path, identity.run_id).identity == identity


def test_interrupted_v3_migration_never_admits_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from collections.abc import Sequence

    from test_v3_execution_settings import settings

    from researchassistant.research.v2_orchestrator import _v3_run_scope
    from researchassistant.storage import store_schema, v3_worker
    from researchassistant.storage.sqlite_policy import PolicyConnection

    path = tmp_path / "upgrade.sqlite"
    run_id = uuid4()
    with sqlite3.connect(path) as db:
        db.row_factory = sqlite3.Row
        store_schema._initialize_schema(db, target_version=18)
    before = path.read_bytes()
    execute = PolicyConnection.execute

    def interrupt(
        conn: PolicyConnection, sql: str, parameters: Sequence[object] = ()
    ) -> sqlite3.Cursor:
        if sql.startswith("CREATE TABLE IF NOT EXISTS v3_journal"):
            assert conn.in_transaction
            raise KeyboardInterrupt
        return execute(conn, sql, parameters)

    with monkeypatch.context() as patch:
        patch.setattr(PolicyConnection, "execute", interrupt)
        with (
            pytest.raises(KeyboardInterrupt),
            _v3_run_scope(path, run_id, "Exact Claim", settings(), lambda: NOW),
        ):
            pytest.fail("interrupted migration admitted work")
    assert path.read_bytes() == before
    assert v3_worker.lookup(path, run_id) is None
    with _v3_run_scope(path, run_id, "Exact Claim", settings(), lambda: NOW) as identity:
        assert read_checkpoint(path, run_id).identity == identity


def test_forecast_index_matches_history_and_rolls_back(tmp_path: Path) -> None:
    from test_v3_budget import Adapter, owner, request, work

    from researchassistant.providers.llm import LLMStage
    from researchassistant.storage.model_accounting_store import v3_observations
    from researchassistant.storage.v3_transactions import Transaction, budget_transaction

    path = tmp_path / "forecast.sqlite"

    def check_run(count: int) -> None:
        with owner(path) as budget:
            budget.dispatch_model(
                request(budget, LLMStage.SCOUT),
                provider=Adapter(budget),
                owner=uuid4(),
                round_number=1,
            )
            family = work(budget, LLMStage.SCOUT).identity
            assert family is not None

            def verify(conn: sqlite3.Connection) -> None:
                indexed = v3_observations(conn, family, indexed=True)
                assert len(indexed) == count
                assert indexed == v3_observations(conn, family)

            def interrupt(conn: sqlite3.Connection) -> None:
                verify(conn)
                conn.execute(
                    """INSERT INTO v3_journal
                       SELECT run_id, revision + 100, artifact_key || '/rollback',
                              artifact_type, payload_json, payload_sha256, created_at
                       FROM v3_journal WHERE artifact_type='BudgetStart' LIMIT 1"""
                )
                assert (
                    conn.execute("SELECT count(*) FROM temp.v3_forecast_starts").fetchone()[0]
                    == count + 1
                )
                raise RuntimeError("rollback")

            with (
                pytest.raises(RuntimeError, match="rollback"),
                budget_transaction(path, budget.run) as (tx, _),
            ):
                assert isinstance(tx, Transaction)
                tx.call(interrupt)
            with budget_transaction(path, budget.run) as (tx, _):
                assert isinstance(tx, Transaction)
                tx.call(verify)

    check_run(1)
    check_run(2)
