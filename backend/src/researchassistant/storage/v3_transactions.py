"""Schema-19 identity, append-only journal and verified finding projections."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import quote
from uuid import UUID

from researchassistant.contracts.model_contracts import RunStatus, Stage
from researchassistant.contracts.research_policy import (
    V2_PIPELINE_IDENTITY,
    V2_POLICY_IDENTITY,
    V2PipelineIdentity,
    canonical_v2_artifact_json,
)
from researchassistant.contracts.v3_common import IncompatibleRun, V3Model, digest, fingerprint
from researchassistant.contracts.v3_run import RunIdentity, V3Run
from researchassistant.storage import store
from researchassistant.storage.sqlite_policy import connect_database
from researchassistant.storage.store_schema import (
    V3_FINDINGS_SCHEMA_VERSION,
    validate_recorded_database,
)
from researchassistant.storage.store_types import _dt_to_iso, _require_aware_datetime
from researchassistant.storage.v2_transactions import _row_to_v2_artifact
from researchassistant.storage.v3_checkpoint import (
    EVENT_TYPES,
    Checkpoint,
    Event,
    Replay,
    event_key,
)

_PROJECTIONS = ("v3_assignments", "v3_findings", "v3_quotes", "v3_completions", "v3_releases")


class Receipt(V3Model):
    revision: int
    inserted: bool


@contextmanager
def _write(path: Path) -> Iterator[sqlite3.Connection]:
    """No create, bootstrap, network, retry or shared worker transaction."""
    resolved = path.resolve()
    conn = connect_database(
        f"file:{quote(resolved.as_posix(), safe='/')}?mode=rw", uri=True, database_path=resolved
    )
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        if validate_recorded_database(conn, allow_pending=False) != V3_FINDINGS_SCHEMA_VERSION:
            raise IncompatibleRun("V3 requires writable schema initialization")
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def _identity(conn: sqlite3.Connection, run_id: UUID) -> V3Run:
    row = conn.execute(
        """SELECT v.*, r.raw_claim, r.created_at AS started FROM v3_runs v
           JOIN runs r USING(run_id) WHERE v.run_id=?""",
        (str(run_id),),
    ).fetchone()
    if row is None:
        raise IncompatibleRun("no V3 identity for this run")
    value = V3Run.model_validate_json(row["payload_json"])
    if (
        value.run_id != run_id
        or row["raw_claim"] != value.raw_claim
        or row["started"] != row["created_at"]
        or fingerprint(value) != row["payload_sha256"]
        or canonical_v2_artifact_json(value) != row["payload_json"]
    ):
        raise IncompatibleRun("corrupt V3 identity or manifest")
    return value


def saved_identity(path: Path, run_id: UUID, *, requesting_v3: bool) -> RunIdentity | None:
    """Under the run lock, reject family drift *before* intentional writable initialization."""
    if not path.exists():
        return None
    with store._read_connection(path) as conn:
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if (
            "v3_runs" in tables
            and conn.execute("SELECT 1 FROM v3_runs WHERE run_id=?", (str(run_id),)).fetchone()
        ):
            if conn.execute(
                "SELECT 1 FROM runs WHERE run_id=? AND status=?",
                (str(run_id), RunStatus.COMPLETED.value),
            ).fetchone():
                raise IncompatibleRun("a completed V3 manifest cannot resume")
            return _identity(conn, run_id)
        if "v2_run_identities" in tables:
            row = conn.execute(
                "SELECT pipeline_identity,policy_identity FROM v2_run_identities WHERE run_id=?",
                (str(run_id),),
            ).fetchone()
            if row:
                if tuple(row) != (V2_PIPELINE_IDENTITY, V2_POLICY_IDENTITY):
                    raise IncompatibleRun("unknown V2 run family")
                return V2PipelineIdentity()
        if (
            requesting_v3
            and "runs" in tables
            and conn.execute("SELECT 1 FROM runs WHERE run_id=?", (str(run_id),)).fetchone()
        ):
            raise IncompatibleRun("cannot adopt a historical manifest")
    return None


def begin_run(path: Path, identity: V3Run, created_at: datetime) -> None:
    """Create the manifest and executable authority together, never adopt an existing run."""
    _require_aware_datetime(created_at, "created_at")
    value = V3Run.model_validate(identity)
    timestamp = _dt_to_iso(created_at)
    with _write(path) as conn:
        conn.execute(
            """INSERT INTO runs
            (run_id,status,raw_claim,current_stage,created_at,updated_at,completed_at)
            VALUES (?,?,?,?,?,?,NULL)""",
            (
                str(value.run_id),
                RunStatus.PLANNED.value,
                value.raw_claim,
                Stage.CLAIM_PLANNER.value,
                timestamp,
                timestamp,
            ),
        )
        conn.execute(
            "INSERT INTO v3_runs VALUES (?,?,?,?)",
            (str(value.run_id), canonical_v2_artifact_json(value), fingerprint(value), timestamp),
        )


def _restore(
    conn: sqlite3.Connection, identity: V3Run, *, damaged: set[str] | None = None
) -> Replay:
    return replay_snapshot(detach(conn, identity), damaged=damaged)


@dataclass(frozen=True)
class JournalSnapshot:
    identity: V3Run
    records: tuple[sqlite3.Row, ...]
    indexes: tuple[tuple[str, tuple[sqlite3.Row, ...]], ...]


def detach(conn: sqlite3.Connection, identity: V3Run) -> JournalSnapshot:
    owner = (str(identity.run_id),)
    return JournalSnapshot(
        identity,
        tuple(conn.execute("SELECT * FROM v3_journal WHERE run_id=? ORDER BY revision", owner)),
        tuple(
            (table, tuple(conn.execute(f"SELECT * FROM {table} WHERE run_id=?", owner)))
            for table in _PROJECTIONS
        ),
    )


def replay_snapshot(snapshot: JournalSnapshot, *, damaged: set[str] | None = None) -> Replay:
    replay = Replay(snapshot.identity)
    for row in snapshot.records:
        # Same canonical, hash-checked envelope as the historical journal. Type dispatch
        # and identity ownership remain exclusive to this family.
        artifact = _row_to_v2_artifact(row)
        contract = EVENT_TYPES.get(artifact.artifact_type)
        if contract is None or row["revision"] != replay.revision + 1:
            raise ValueError("unrecognized or missing V3 checkpoint")
        event = contract.model_validate_json(artifact.payload_json)
        if (
            event_key(event) != artifact.artifact_key
            or canonical_v2_artifact_json(event) != artifact.payload_json
        ):
            raise ValueError("V3 checkpoint key or canonical payload mismatch")
        replay.apply(event)
    for table, records in snapshot.indexes:
        actual = {tuple(row) for row in records}
        mismatch = actual.symmetric_difference(replay.rows[table])
        if mismatch and damaged is not None and table in {"v3_findings", "v3_quotes"}:
            # Only a verified journal can isolate damage in a derived item index.
            position = 4 if table == "v3_findings" else 1
            damaged.update(str(row[position]) for row in mismatch)
        elif mismatch:
            raise ValueError(f"inconsistent V3 projection: {table}")
    return replay


def read_checkpoint(path: Path, run_id: UUID) -> Checkpoint:
    """One noncreating, schema-validated snapshot, including all committed siblings."""
    with store.open_read_only_store(path) as reader:
        if reader.compatibility.schema_version != V3_FINDINGS_SCHEMA_VERSION:
            raise IncompatibleRun("historical database has no V3 journal")
        return _restore(reader.connection, _identity(reader.connection, run_id)).checkpoint()


def append(path: Path, identity: V3Run, event: Event, created_at: datetime) -> Receipt:
    """Publish exactly once. A repeated intent receipt never permits another send."""
    _require_aware_datetime(created_at, "created_at")
    with _write(path) as conn:
        saved = _identity(conn, identity.run_id)
        if fingerprint(saved) != fingerprint(identity):
            raise IncompatibleRun("V3 identity has changed")
        replay = _restore(conn, saved)
        return publish(conn, replay, event, created_at)


@contextmanager
def budget_transaction(path: Path, identity: V3Run) -> Iterator[tuple[sqlite3.Connection, Replay]]:
    """Serialize the balance check with the resulting hold or physical start."""
    with _write(path) as conn:
        saved = _identity(conn, identity.run_id)
        if fingerprint(saved) != fingerprint(identity):
            raise IncompatibleRun("V3 budget identity changed")
        replay = _restore(conn, saved)
        if replay.release:
            raise IncompatibleRun("released run")
        yield conn, replay


def publish(
    conn: sqlite3.Connection, replay: Replay, event: Event, created_at: datetime
) -> Receipt:
    """Append inside the caller's existing write transaction."""
    _require_aware_datetime(created_at, "created_at")
    contract = EVENT_TYPES.get(type(event).__name__)
    if type(event) is not contract:
        raise TypeError("unrecognized V3 event")
    payload = canonical_v2_artifact_json(event)
    value = contract.model_validate_json(payload)
    key = event_key(value)
    if key in replay.events:
        row = conn.execute(
            "SELECT revision,payload_json FROM v3_journal WHERE run_id=? AND artifact_key=?",
            (replay.owner, key),
        ).fetchone()
        if row["payload_json"] != payload:
            raise ValueError("contradictory V3 checkpoint")
        return Receipt(revision=row["revision"], inserted=False)
    counts = {table: len(replay.rows[table]) for table in _PROJECTIONS}
    replay.apply(value)
    conn.execute(
        "INSERT INTO v3_journal VALUES (?,?,?,?,?,?,?)",
        (
            replay.owner,
            replay.revision,
            key,
            type(value).__name__,
            payload,
            digest(payload),
            _dt_to_iso(created_at),
        ),
    )
    for table in _PROJECTIONS:
        new = replay.rows[table][counts[table] :]
        if new:
            parameters = ",".join("?" for _ in new[0])
            conn.executemany(f"INSERT INTO {table} VALUES ({parameters})", new)
    if replay.release and replay.release.publication:
        _complete(conn, replay.owner, _dt_to_iso(created_at))
    return Receipt(revision=replay.revision, inserted=True)


def optional_checkpoint(reader: store.ReadOnlyStore, run_id: UUID) -> Checkpoint | None:
    snapshot = optional_snapshot(reader, run_id)
    return replay_snapshot(snapshot).checkpoint() if snapshot else None


def optional_snapshot(reader: store.ReadOnlyStore, run_id: UUID) -> JournalSnapshot | None:
    if (
        reader.compatibility.schema_version != V3_FINDINGS_SCHEMA_VERSION
        or not reader.connection.execute(
            "SELECT 1 FROM v3_runs WHERE run_id=?", (str(run_id),)
        ).fetchone()
    ):
        return None
    return detach(reader.connection, _identity(reader.connection, run_id))


def _complete(conn: sqlite3.Connection, owner: str, timestamp: str) -> None:
    updated = conn.execute(
        """UPDATE runs SET status='completed', current_stage=?, updated_at=?, completed_at=?
        WHERE run_id=? AND status IN ('planned','running')
          AND NOT EXISTS (SELECT 1 FROM run_cancellations WHERE run_id=runs.run_id)""",
        (Stage.FINAL_RENDERER_VALIDATOR.value, timestamp, timestamp, owner),
    )
    if updated.rowcount != 1:
        raise ValueError("terminal or cancelled V3 manifest or cancellation requested")


def restore_terminal(path: Path, identity: V3Run) -> None:
    """Repair only a missing completion marker under the run lock, never dispatch."""
    with _write(path) as conn:
        if _identity(conn, identity.run_id) != identity:
            raise IncompatibleRun("changed V3 identity")
        replay = _restore(conn, identity)
        if not replay.release or not replay.release.publication:
            raise ValueError("no validated publication")
        timestamp = conn.execute(
            "SELECT created_at FROM v3_journal WHERE run_id=? AND artifact_key='release'",
            (replay.owner,),
        ).fetchone()[0]
        _complete(conn, replay.owner, timestamp)
