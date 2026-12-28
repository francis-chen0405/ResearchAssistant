"""Offline crash, replay and ownership checks for the internal run owner."""

import json
import sqlite3
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from test_v3_execution_settings import settings
from test_v3_handoffs import NOW, run, sample, settle

from researchassistant.contracts.research_directions import ResearchDirection
from researchassistant.contracts.research_policy import V2PipelineIdentity
from researchassistant.contracts.v3_actions import Assignment
from researchassistant.contracts.v3_common import IncompatibleRun, digest, fingerprint
from researchassistant.contracts.v3_evidence import (
    AnalysisGroup,
    Attempt,
    Extraction,
    FinalOrder,
    Outcome,
    Ranking,
    Settlement,
    Withheld,
)
from researchassistant.contracts.v3_run import V3Run
from researchassistant.research.v2_orchestrator import _v3_run_scope
from researchassistant.storage import store, store_schema
from researchassistant.storage.sqlite_policy import DatabaseBusyError
from researchassistant.storage.v3_transactions import append, read_checkpoint


def intent(item: Assignment | AnalysisGroup, number: int = 1) -> Attempt:
    return Attempt(
        source=item.source,
        group_id=item.group_id if isinstance(item, AnalysisGroup) else None,
        input_sha256=fingerprint(item),
        number=number,
        physical_id=uuid4(),
    )


def prepare(
    path: Path, *, extract: bool = True, historical: bool = False
) -> tuple[V3Run, Assignment, Extraction]:
    config = settings()
    if historical:
        config = config.model_copy(
            update={
                "routes": tuple(
                    r for r in config.routes if r.stage not in {"synthesizer", "reviewer"}
                )
            }
        )
    with _v3_run_scope(path, uuid4(), "Exact Claim", config, lambda: NOW) as identity:
        history, assigned, extracted = sample(identity)
        for value in (*history.gaps, *history.actions, assigned):
            assert append(path, identity, value, NOW).inserted
        if extract:
            attempt = intent(assigned)
            append(path, identity, attempt, NOW)
            append(
                path, identity, Outcome(attempt=attempt, state="completed", result=extracted), NOW
            )
        return identity, assigned, extracted


def finish(path: Path, value: V3Run, result: Settlement) -> Outcome:
    attempt = intent(result.group)
    assert append(path, value, attempt, NOW).inserted
    outcome = Outcome(attempt=attempt, state="completed", result=result)
    append(path, value, outcome, NOW)
    return outcome


def counts(path: Path) -> tuple[int, ...]:
    with closing(sqlite3.connect(path)) as conn:
        return tuple(
            conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in ("v3_findings", "v3_quotes", "v3_completions", "v3_releases")
        )


def test_crash_between_groups_release_and_replay(tmp_path: Path) -> None:
    path = tmp_path / "journal #?.sqlite"
    # Historical contract-only journals predate final review and publication.
    identity, assigned, extracted = prepare(path, historical=True)
    first, second = extracted.groups
    saved = finish(path, identity, settle(first))
    assert counts(path) == (4, 12, 0, 0)
    before = path.read_bytes(), path.stat().st_mtime_ns
    with _v3_run_scope(
        path, identity.run_id, identity.raw_claim, identity.settings, lambda: NOW
    ) as value:
        state = read_checkpoint(path, value.run_id)
        assert state.unstarted_groups == (second,)
        assert state.live.analysis_pending == (second.group_id,)
        assert state.settlements == (saved.result,) and not state.completed_sources
        assert state.assignments == (assigned,) and len(assigned.origin_ids) == 2
        assert not append(path, value, saved, NOW + timedelta(days=1)).inserted
        assert not append(path, value, saved.attempt, NOW).inserted
        with pytest.raises(ValueError, match="contradictory"):
            append(path, value, saved.model_copy(update={"result": settle(first)}), NOW)
        assert (path.read_bytes(), path.stat().st_mtime_ns) == before
        finish(path, value, settle(second))
        state = read_checkpoint(path, value.run_id)
        assert state.completed_sources == (assigned.source.source_id,)
        assert not state.unstarted_groups and not state.live.analysis_pending
        assert counts(path) == (8, 24, 1, 0)
        order = FinalOrder(
            run=value.ref,
            revision=state.live.revision,
            rankings=tuple(
                Ranking(
                    direction=d,
                    source=assigned.source,
                    finding_ids=extracted.finding_ids[i::2],
                    numerator=4,
                    denominator=1,
                    recommended=True,
                )
                for i, d in enumerate((ResearchDirection.CHALLENGE, ResearchDirection.SUPPORT))
            ),
            release_sha256=digest("released"),
        )
        append(path, value, order, NOW)
        assert read_checkpoint(path, value.run_id).release == order
        assert counts(path) == (8, 24, 1, 1)
    with (
        pytest.raises(IncompatibleRun),
        _v3_run_scope(path, value.run_id, value.raw_claim, value.settings, lambda: NOW),
    ):
        pytest.fail("released run cannot execute")


def test_rejection_atomicity_and_checksum_valid_tampering(tmp_path: Path) -> None:
    path = tmp_path / "atomic.db"
    value, _, extracted = prepare(path)
    first, second = extracted.groups
    attempt = intent(first)
    append(path, value, attempt, NOW)
    result = settle(first)
    withheld = Withheld(state="rejected", finding_id=first.members[0], reason="invalid primary")
    mixed = Settlement(group=first, items=(withheld, *result.items[1:]))
    outcome = Outcome(attempt=attempt, state="completed", result=mixed)
    with sqlite3.connect(path) as conn:
        conn.execute("""CREATE TRIGGER simulate_crash BEFORE INSERT ON v3_quotes
            BEGIN SELECT RAISE(ABORT,'checkpoint failure'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="checkpoint failure"):
        append(path, value, outcome, NOW)
    assert counts(path) == (0, 0, 0, 0)
    assert read_checkpoint(path, value.run_id).uncertain == (attempt,)
    with sqlite3.connect(path) as conn:
        conn.execute("DROP TRIGGER simulate_crash")
    append(path, value, outcome, NOW)
    blocked = Settlement(
        group=second,
        items=tuple(
            Withheld(state="budget_blocked", finding_id=member, reason="no allowance")
            for member in second.members
        ),
    )
    append(path, value, blocked, NOW)
    assert counts(path) == (8, 9, 1, 0)
    assert read_checkpoint(path, value.run_id).settlements == (mixed, blocked)
    with sqlite3.connect(path) as conn:
        for table in ("v3_journal", "v3_assignments", "v3_findings", "v3_quotes", "v3_completions"):
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                conn.execute(f"DELETE FROM {table}")
        trigger = conn.execute(
            "SELECT sql FROM sqlite_master WHERE name='v3_journal_immutable_update'"
        ).fetchone()[0]
        conn.execute("DROP TRIGGER v3_journal_immutable_update")
        key = f"outcome/{attempt.physical_id}"
        raw = json.loads(
            conn.execute(
                "SELECT payload_json FROM v3_journal WHERE artifact_key=?", (key,)
            ).fetchone()[0]
        )
        raw["result"]["items"][1]["assessment"]["statement"] = "invented"
        body = json.dumps(raw, sort_keys=True, separators=(",", ":"))
        conn.execute(
            "UPDATE v3_journal SET payload_json=?,payload_sha256=? WHERE artifact_key=?",
            (body, digest(body), key),
        )
        conn.execute(trigger)
    with pytest.raises(ValueError, match="inconsistent V3 projection"):
        read_checkpoint(path, value.run_id)
    with pytest.raises(ValueError, match="inconsistent V3 projection"):
        append(path, value, outcome, NOW)


def test_unknown_transport_and_wrong_ownership(tmp_path: Path) -> None:
    path = tmp_path / "unknown.db"
    value, assigned, extracted = prepare(path, extract=False)
    with pytest.raises(ValueError, match="assignment"):
        append(
            path,
            value,
            intent(assigned).model_copy(
                update={"source": assigned.source.model_copy(update={"snapshot_id": uuid4()})}
            ),
            NOW,
        )
    with pytest.raises(ValueError, match="foreign"):
        append(path, value, sample(run())[0].gaps[0], NOW)
    with pytest.raises(ValueError, match="wrong group"):
        append(path, value, intent(extracted.groups[0]), NOW)
    first = intent(assigned)
    append(path, value, first, NOW)
    with pytest.raises(ValueError, match="unresolved"):
        append(path, value, intent(assigned, 2), NOW)
    append(path, value, Outcome(attempt=first, state="unknown"), NOW)
    with pytest.raises(ValueError, match="unknown"):
        append(path, value, intent(assigned, 2), NOW)
    assert read_checkpoint(path, value.run_id).uncertain == (first,)


def test_invalid_extraction_repair_is_identical_and_consumes_source_capacity(
    tmp_path: Path,
) -> None:
    path = tmp_path / "repair.db"
    value, assigned, extracted = prepare(path, extract=False)
    first = intent(assigned)
    append(path, value, first, NOW)
    append(path, value, Outcome(attempt=first, state="invalid_output"), NOW)
    second = intent(assigned, 2)
    with pytest.raises(ValueError, match="changed"):
        append(path, value, second.model_copy(update={"input_sha256": digest("new")}), NOW)
    append(path, value, second, NOW)
    append(path, value, Outcome(attempt=second, state="completed", result=extracted), NOW)
    finish(path, value, settle(extracted.groups[0]))
    with pytest.raises(ValueError, match="allowance"):
        append(path, value, intent(extracted.groups[1]), NOW)


def test_noncreating_read_replacement_and_pinned_snapshot(tmp_path: Path) -> None:
    path = tmp_path / "view.db"
    with pytest.raises(store.DatabaseCompatibilityError):
        read_checkpoint(path, uuid4())
    assert not path.exists()
    value, _, extracted = prepare(path)
    with sqlite3.connect(path) as conn:
        assert conn.execute("PRAGMA journal_mode=WAL").fetchall() == [("wal",)]
    with store.open_read_only_store(path) as reader:
        before = reader.connection.execute("SELECT count(*) FROM v3_findings").fetchone()[0]
        finish(path, value, settle(extracted.groups[0]))
        assert (
            reader.connection.execute("SELECT count(*) FROM v3_findings").fetchone()[0]
            == before
            == 0
        )
        assert len(read_checkpoint(path, value.run_id).settlements) == 1
    conn.close()
    assert read_checkpoint(path, value.run_id).live.settled == (extracted.groups[0].group_id,)


def test_replaced_database_is_revalidated(tmp_path: Path) -> None:
    # Replace a self-contained rollback-journal file, never just one file of a WAL set.
    path = tmp_path / "current.db"
    value, _, _ = prepare(path)
    assert read_checkpoint(path, value.run_id).identity == value
    other = tmp_path / "other.db"
    replacement, _, _ = prepare(other)
    other.replace(path)
    with pytest.raises(IncompatibleRun):
        read_checkpoint(path, value.run_id)
    assert read_checkpoint(path, replacement.run_id).identity == replacement


@pytest.mark.slow
def test_contention_does_not_replay_intent(tmp_path: Path) -> None:
    path = tmp_path / "busy.db"
    value, assigned, _ = prepare(path, extract=False)
    with closing(sqlite3.connect(path)) as other:
        other.execute("BEGIN IMMEDIATE")
        with pytest.raises(DatabaseBusyError):
            append(path, value, intent(assigned), NOW)
        assert not read_checkpoint(path, value.run_id).attempts
    assert not read_checkpoint(path, value.run_id).attempts


def test_family_and_settings_refused_before_mutation(tmp_path: Path) -> None:
    path = tmp_path / "family.db"
    value, _, _ = prepare(path)
    before = path.read_bytes(), path.stat().st_mtime_ns
    with pytest.raises(sqlite3.IntegrityError):
        store.insert_v2_pipeline_identity(str(path), value.run_id, V2PipelineIdentity(), NOW)
    changed = value.settings.model_copy(update={"controls_fingerprint": digest("different")})
    with (
        pytest.raises(IncompatibleRun),
        _v3_run_scope(path, value.run_id, value.raw_claim, changed, lambda: NOW),
    ):
        pytest.fail("incompatible resume dispatched")
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before
    old = tmp_path / "old.db"
    with sqlite3.connect(old) as conn:
        conn.row_factory = sqlite3.Row
        store_schema._initialize_schema(conn, target_version=18)
        conn.execute(
            "INSERT INTO runs VALUES (?,?,?,?,?,?,NULL)",
            (
                str(value.run_id),
                "planned",
                value.raw_claim,
                "claim_planner",
                NOW.isoformat(),
                NOW.isoformat(),
            ),
        )
    store.insert_v2_pipeline_identity(str(old), value.run_id, V2PipelineIdentity(), NOW)
    original = old.read_bytes(), old.stat().st_mtime_ns
    with (
        pytest.raises(IncompatibleRun),
        _v3_run_scope(old, value.run_id, value.raw_claim, value.settings, lambda: NOW),
    ):
        pytest.fail("historical run dispatched")
    assert (old.read_bytes(), old.stat().st_mtime_ns) == original


def test_production_owner_stops_before_bootstrap_or_send(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import test_product_discovery_pipeline as product

    from researchassistant.contracts.model_contracts import ResearchControls
    from researchassistant.research import v2_orchestrator

    path = tmp_path / "staged.db"
    value, _, _ = prepare(path)

    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("entered writable startup with an incompatible family")

    monkeypatch.setattr(v2_orchestrator, "init_db", forbidden)
    search = product.phase12._Search(unique_results=True)
    with pytest.raises(IncompatibleRun):
        product._run(path, ResearchControls(), run_id=value.run_id, search=search)
    assert not search.requests


def test_unsettled_intent_blocks_reentry_and_material_change_requires_admission(
    tmp_path: Path,
) -> None:
    from researchassistant.contracts.v3_actions import MaterialChange

    path = tmp_path / "incomplete.db"
    value, _, extracted = prepare(path)
    group = extracted.groups[0]
    change = MaterialChange(
        run=value.ref, revision=6, kind="new_finding", evidence_id=group.members[0]
    )
    with pytest.raises(ValueError, match="material change"):
        append(path, value, change, NOW)
    attempt = intent(group)
    append(path, value, attempt, NOW)
    with (
        pytest.raises(IncompatibleRun, match="reconciliation"),
        _v3_run_scope(path, value.run_id, value.raw_claim, value.settings, lambda: NOW),
    ):
        pytest.fail("unresolved attempt cannot dispatch")
    outcome = Outcome(attempt=attempt, state="completed", result=settle(group))
    receipt = append(path, value, outcome, NOW)
    current = change.model_copy(update={"revision": receipt.revision})
    append(path, value, current, NOW)
    assert read_checkpoint(path, value.run_id).changes == (current,)
