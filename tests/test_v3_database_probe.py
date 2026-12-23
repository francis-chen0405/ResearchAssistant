"""Deterministic checks for the optional V3 measurement instrumentation."""

from pathlib import Path

from test_v3_handoffs import NOW
from test_v3_restart import prepare
from v3_database_probe import DatabaseProbe

from researchassistant.api.application_services.live_sources import read_live_sources
from researchassistant.storage import v3_transactions
from researchassistant.storage.v3_transactions import read_checkpoint


def test_probe_counts_real_and_repeated_integrity_checks(tmp_path: Path) -> None:
    path = tmp_path / "fixture.sqlite"
    identity, _, _ = prepare(path)
    with DatabaseProbe() as probe:
        first = read_checkpoint(path, identity.run_id)
        one = probe.counts.copy()
        second = read_checkpoint(path, identity.run_id)
        two = probe.counts.copy()
    assert first == second
    assert one["connections"] == 1
    assert one["quick_checks"] == one["foreign_key_checks"] == 1
    assert one["replays"] == 1
    assert one["events_replayed"] > 0
    assert one["select_statements"] > 0
    for name in (
        "connections",
        "quick_checks",
        "foreign_key_checks",
        "replays",
        "events_replayed",
        "select_statements",
    ):
        assert two[name] == 2 * one[name]


def test_probe_counts_replay_on_unchanged_source_page(tmp_path: Path) -> None:
    path = tmp_path / "fixture.sqlite"
    identity, _, _ = prepare(path)
    first = read_live_sources(str(path), identity.run_id, scope="all", limit=25)
    assert first is not None
    with DatabaseProbe() as probe:
        unchanged = read_live_sources(
            str(path), identity.run_id, scope="all", limit=25, known=first.revision
        )
    assert unchanged is not None and unchanged.unchanged
    assert probe.counts["connections"] == 1
    assert probe.counts["quick_checks"] == 1
    assert probe.counts["replays"] == 1
    assert probe.counts["events_replayed"] > 0


def test_probe_measures_transaction_lock_and_append(tmp_path: Path) -> None:
    path = tmp_path / "fixture.sqlite"
    identity, assignment, _ = prepare(path)
    with DatabaseProbe() as probe:
        receipt = v3_transactions.append(path, identity, assignment, NOW)
    assert not receipt.inserted
    assert probe.counts["write_lock_attempts"] == 1
    assert probe.counts["append"] == 1
    assert probe.counts["publish"] == 1
    assert probe.timings_ns["write_lock_wait"] > 0
    assert probe.timings_ns["write_lock_hold"] > 0
    assert not probe._held
