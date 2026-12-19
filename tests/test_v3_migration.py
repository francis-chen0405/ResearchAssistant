"""Generated schema-18 upgrade and rollback checks; no historical stores are touched."""

from __future__ import annotations

import hashlib
import sqlite3
import stat
from pathlib import Path
from typing import Any

import pytest

from researchassistant.storage import database_recovery, store_schema
from researchassistant.storage.database_recovery import BackupPolicy, list_backups
from researchassistant.storage.store import init_db


def _boundary(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        store_schema._initialize_schema(conn, target_version=18)
        conn.execute(
            "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                "fixture-run",
                "running",
                "Exact claim",
                "claim_planner",
                "2026-01-01T00:00:00+00:00",
                "2026-01-02T00:00:00+00:00",
                None,
            ),
        )
        conn.execute("CREATE INDEX fixture_run_status ON runs(status)")
        conn.execute(
            "CREATE TRIGGER fixture_run_delete BEFORE DELETE ON runs "
            "BEGIN SELECT RAISE(ABORT, 'protected'); END"
        )
        conn.commit()
    finally:
        conn.close()


def _snapshot(path: Path) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]]]:
    with sqlite3.connect(path) as conn:
        rows = conn.execute("SELECT * FROM runs ORDER BY run_id").fetchall()
        objects = conn.execute(
            "SELECT type, name, sql FROM sqlite_master "
            "WHERE name IN ('fixture_run_status', 'fixture_run_delete') ORDER BY name"
        ).fetchall()
    return rows, objects


def _file_state(path: Path) -> tuple[str, int]:
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


def _version(path: Path) -> int:
    with sqlite3.connect(path) as conn:
        return conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]


def test_schema18_upgrade_retains_rows_objects_and_private_verified_backup(tmp_path: Path) -> None:
    path = tmp_path / "source.sqlite"
    _boundary(path)
    before = _snapshot(path)
    with sqlite3.connect(path) as conn:
        prior_digest = database_recovery._content_digest(conn)
    policy = BackupPolicy(directory=tmp_path / "backups")
    init_db(str(path), backup_policy=policy)
    assert _version(path) == 19
    assert _snapshot(path) == before
    records = list_backups(path, policy=policy)
    assert len(records) == 1 and records[0].schema_version == 18
    assert _version(records[0].path) == 18
    assert _snapshot(records[0].path) == before
    assert stat.S_IMODE(records[0].path.stat().st_mode) & 0o077 == 0
    with sqlite3.connect(records[0].path) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert database_recovery._content_digest(conn) == prior_digest
    before_retry = _file_state(path)
    init_db(str(path), backup_policy=policy)
    assert _file_state(path) == before_retry
    assert records[0] in list_backups(path, policy=policy)


def test_backup_failure_leaves_bytes_and_mtime_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "source.sqlite"
    _boundary(path)
    before = _file_state(path)
    policy = BackupPolicy(directory=tmp_path / "backups")

    def fail(*args: object, **kwargs: object) -> None:
        raise OSError("injected backup failure")

    monkeypatch.setattr(database_recovery, "create_upgrade_backup", fail)
    with pytest.raises(OSError, match="injected backup failure"):
        init_db(str(path), backup_policy=policy)
    assert _file_state(path) == before
    assert list_backups(path, policy=policy) == []


class _FailingConnection:
    def __init__(self, conn: sqlite3.Connection, point: str) -> None:
        self.conn = conn
        self.point = point
        self.ddl_seen = False

    def execute(self, sql: str, *args: Any, **kwargs: Any) -> sqlite3.Cursor:
        lowered = " ".join(sql.lower().split())
        if lowered.startswith("create table") and "v3_runs" in lowered:
            self.ddl_seen = True
        if self.point == "ddl" and lowered.startswith("create table") and "v3_journal" in lowered:
            raise sqlite3.OperationalError("injected ddl failure")
        return self.conn.execute(sql, *args, **kwargs)

    def commit(self) -> None:
        if self.point == "commit" and self.ddl_seen:
            raise sqlite3.OperationalError("injected commit failure")
        self.conn.commit()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.conn, name)


@pytest.mark.parametrize("point", ["ddl", "commit"])
def test_migration_failure_rolls_back_and_retains_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, point: str
) -> None:
    path = tmp_path / "source.sqlite"
    _boundary(path)
    prior = _snapshot(path)
    policy = BackupPolicy(directory=tmp_path / "backups")
    store_schema._canonical_boundaries()
    migration = store_schema._apply_v3_findings_migration

    def fail_migration(conn: sqlite3.Connection) -> None:
        migration(_FailingConnection(conn, point))

    monkeypatch.setattr(store_schema, "_apply_v3_findings_migration", fail_migration)
    with pytest.raises(sqlite3.OperationalError, match=f"injected {point} failure"):
        init_db(str(path), backup_policy=policy)
    assert _version(path) == 18
    assert _snapshot(path) == prior
    with sqlite3.connect(path) as conn:
        assert (
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='v3_runs'"
            ).fetchone()
            is None
        )
    records = list_backups(path, policy=policy)
    assert len(records) == 1 and _version(records[0].path) == 18
    assert _snapshot(records[0].path) == prior
    monkeypatch.setattr(store_schema, "_apply_v3_findings_migration", migration)
    init_db(str(path), backup_policy=policy)
    assert _version(path) == 19
    assert records[0] in list_backups(path, policy=policy)


def test_corrupt_store_fails_before_mutation(tmp_path: Path) -> None:
    path = tmp_path / "corrupt.sqlite"
    _boundary(path)
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE schema_migrations SET description='forged' WHERE version=18")
    before = _file_state(path)
    policy = BackupPolicy(directory=tmp_path / "backups")
    with pytest.raises(store_schema.RecordedSchemaError):
        init_db(str(path), backup_policy=policy)
    assert _file_state(path) == before
    assert list_backups(path, policy=policy) == []


@pytest.mark.parametrize("damaged", [False, True])
def test_upgrade_hash_preflight_preserves_original_artifact(tmp_path: Path, damaged: bool) -> None:
    path = tmp_path / "artifact.sqlite"
    policy = BackupPolicy(directory=tmp_path / "copies")
    _boundary(path)
    payload = '{"claim":"Preserve exact bytes"}'
    stamp = "2026-01-01T00:00:00+00:00"
    expected = hashlib.sha256(payload.encode()).hexdigest()
    artifact = (
        "fixture-run",
        "fixture",
        "V2Fixture",
        payload,
        "b" * 64 if damaged else expected,
        stamp,
    )
    with sqlite3.connect(path) as conn:
        conn.execute(
            "INSERT INTO v2_run_identities VALUES (?,?,?,?)",
            ("fixture-run", "researchassistant-v2", "researchassistant-v2-phase-1", stamp),
        )
        conn.execute("INSERT INTO v2_artifacts VALUES (?,?,?,?,?,?)", artifact)
    before = _file_state(path)
    if damaged:
        with pytest.raises(sqlite3.DatabaseError, match="SHA-256"):
            init_db(str(path), backup_policy=policy)
        assert _file_state(path) == before
        assert not policy.directory.exists()
    else:
        init_db(str(path), backup_policy=policy)
        assert _version(path) == 19
        with sqlite3.connect(path) as conn:
            assert conn.execute("SELECT * FROM v2_artifacts").fetchone() == artifact
