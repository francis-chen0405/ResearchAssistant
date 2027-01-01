"""Offline V3 status inspection uses one saved, validated checkpoint."""

from pathlib import Path
from uuid import UUID, uuid4

import pytest
from test_v3_restart import prepare

from researchassistant.api.application_services.v3_live import review_status
from researchassistant.api.live_progress import snapshot_from_v3_checkpoint
from researchassistant.api.live_service import LiveResearchController
from researchassistant.contracts.models import RunStatus
from researchassistant.contracts.v3_common import digest
from researchassistant.contracts.v3_evidence import FinalOrder
from researchassistant.runtime.application_runtime import CLIExitCode
from researchassistant.storage.sqlite_policy import DatabaseBusyError
from researchassistant.storage.store import open_read_only_store
from researchassistant.storage.v3_transactions import optional_snapshot, read_checkpoint


def test_saved_v3_status_is_read_only_and_run_scoped(tmp_path: Path) -> None:
    path = tmp_path / "research.sqlite"
    identity, _, _ = prepare(path)
    controller = LiveResearchController(environment={})
    before = path.read_bytes()
    status = controller.snapshot(path, identity.run_id)
    assert status.classification == "interrupted"
    assert status.v3_metrics is not None
    assert status.v3_metrics.actions > 0
    assert status.v3_metrics.pending_groups == 2
    assert status.v3_metrics.evidence_status.status == "insufficient"
    assert status.v3_review_status == "not_requested"
    assert status.final_brief is None
    assert path.read_bytes() == before
    with pytest.raises(KeyError):
        controller.snapshot(path, uuid4())
    missing = tmp_path / "missing.sqlite"
    with pytest.raises(KeyError):
        controller.snapshot(missing, identity.run_id)
    assert not missing.exists()


def test_live_status_uses_bounded_active_worker_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from researchassistant.storage import v3_transactions

    path = tmp_path / "research.sqlite"
    path.touch()
    run_id = uuid4()

    def busy(path_arg: Path, run_arg: UUID, *, timeout: float, follow_progress: bool) -> None:
        assert path_arg == path
        assert run_arg == run_id
        assert timeout == 5
        assert follow_progress is False
        raise DatabaseBusyError("worker busy")

    monkeypatch.setattr(v3_transactions, "active_snapshot", busy)
    with pytest.raises(DatabaseBusyError, match="worker busy"):
        LiveResearchController(environment={}).snapshot(path, run_id)


@pytest.mark.parametrize(
    ("status", "classification", "exit_code"),
    [
        (RunStatus.BLOCKED, "blocked", CLIExitCode.BLOCKED),
        (RunStatus.FAILED, "failed", CLIExitCode.FAILED),
        (RunStatus.CANCELLED, "cancelled", CLIExitCode.CANCELLED),
    ],
)
def test_v3_terminal_projection_reports_exit_code(
    tmp_path: Path, status: RunStatus, classification: str, exit_code: CLIExitCode
) -> None:
    path = tmp_path / "research.sqlite"
    identity, _, _ = prepare(path)
    with open_read_only_store(path) as store:
        saved = optional_snapshot(store, identity.run_id)
        manifest = store.read_run(identity.run_id).model_copy(update={"status": status})
    assert saved is not None
    snapshot = snapshot_from_v3_checkpoint(str(path), manifest, saved)
    assert snapshot.classification == classification
    assert snapshot.exit_code == exit_code


def test_v3_inspection_pages_are_bounded_and_scoped(tmp_path: Path) -> None:
    from researchassistant.api.application_services.live_sources import read_live_sources

    path = tmp_path / "research.sqlite"
    identity, _, _ = prepare(path)
    all_rows = read_live_sources(str(path), identity.run_id, scope="all", limit=25)
    trail = read_live_sources(str(path), identity.run_id, scope="trail", limit=25)
    assert all_rows is not None and trail is not None
    assert all_rows.family == "researchassistant-v3"
    assert all_rows.review_status == "not_requested"
    assert all(row.section == "trail" for row in trail.items)
    unchanged = read_live_sources(
        str(path), identity.run_id, scope="all", limit=25, known=all_rows.revision
    )
    assert unchanged is not None and unchanged.unchanged and not unchanged.items


@pytest.mark.parametrize("review", [None, "passed", "failed", "unavailable"])
def test_saved_review_status_is_preserved(tmp_path: Path, review: str | None) -> None:
    path = tmp_path / "research.sqlite"
    identity, _, _ = prepare(path)
    state = read_checkpoint(path, identity.run_id)
    release = FinalOrder(
        run=identity.ref,
        revision=state.live.revision,
        rankings=(),
        release_sha256=digest("saved"),
        review_status=review,
    )
    assert review_status(state.model_copy(update={"release": release}), "completed") == (
        review or "unreviewed"
    )
