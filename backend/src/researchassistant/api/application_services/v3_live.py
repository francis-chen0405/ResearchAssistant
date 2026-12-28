"""Page a single detached journal snapshot. Never retain a reader across requests."""

from base64 import urlsafe_b64encode
from typing import Literal
from uuid import UUID

from pydantic import Field

from researchassistant.api.live_contracts import V3ReviewStatus
from researchassistant.contracts.model_contracts import RunStatus
from researchassistant.contracts.v3_common import V3Model, digest, fingerprint
from researchassistant.contracts.v3_transition import FinalSettlement
from researchassistant.storage.v3_checkpoint import Checkpoint
from researchassistant.storage.v3_metrics import V3Metrics, metrics, terminal_status
from researchassistant.storage.v3_projection import validated
from researchassistant.storage.v3_rows import V3Row, rows
from researchassistant.storage.v3_transactions import ActiveSnapshot


class StalePage(ValueError):
    pass


class V3Page(V3Model):
    family: Literal["researchassistant-v3"]
    run_id: UUID
    revision: str
    unchanged: bool
    status: str
    released: bool
    release_sha256: str | None
    metrics: V3Metrics | None
    review_status: V3ReviewStatus
    review_issues: tuple[str, ...] = ()
    items: tuple[V3Row, ...] = Field(max_length=25)
    total: int
    all_total: int
    next_cursor: str | None


def review_status(state: Checkpoint, status: str) -> V3ReviewStatus:
    """Only a persisted release can establish that independent review passed."""
    if state.release:
        return state.release.review_status or "unreviewed"
    if any(isinstance(event, FinalSettlement) for event in state.rounds):
        return "pending" if status in {"running", "planned"} else "unavailable"
    return "not_requested"


def page(
    state: Checkpoint,
    database: str,
    status: str,
    *,
    cached: ActiveSnapshot | None = None,
    known: str | None,
    cursor: str | None,
    limit: int,
    scope: str,
    work_id: str | None,
) -> V3Page:
    if not 1 <= limit <= 25 or scope not in ("live", "all", "trail"):
        raise ValueError("Invalid source window")
    if cached is not None and cached.state is not state:
        raise StalePage("Source checkpoint changed.")
    view = cached.projection if cached else validated(state)
    inventory = cached.inventory if cached else rows(state, view)
    state_hash = cached.state_hash if cached else fingerprint(state)
    revision = digest(f"{database}/{status}/{state_hash}")
    status = terminal_status(state, RunStatus(status), view).value
    selected = tuple(
        row
        for row in inventory
        if (scope == "all" or (row.section == "trail") == (scope == "trail"))
        and (work_id is None or row.work_id == work_id)
    )

    def token(start: int) -> str:
        binding = digest(f"{revision}/{scope}/{limit}/{start}/{work_id!r}")
        return urlsafe_b64encode(bytes.fromhex(binding)).decode().rstrip("=")

    start = 0
    if cursor is not None:
        start = next((i for i in range(limit, len(selected), limit) if token(i) == cursor), -1)
        if start < 0:
            raise StalePage("Source revision changed. Refresh from the first page.")
    if work_id is not None and known != revision:
        raise StalePage("Refresh before opening source details.")
    unchanged = cursor is None and work_id is None and known == revision
    end = start + limit
    return V3Page(
        family="researchassistant-v3",
        run_id=state.identity.run_id,
        revision=revision,
        unchanged=unchanged,
        status=status,
        release_sha256=state.release.release_sha256
        if status == "completed" and state.release and state.release.publication
        else None,
        released=bool(status == "completed" and state.release and state.release.publication),
        metrics=None
        if unchanged
        else (cached.metrics if cached else metrics(state, view, inventory)),
        review_status=review_status(state, status),
        review_issues=state.release.review_issues if state.release else (),
        items=() if unchanged else selected[start:end],
        total=len(selected),
        all_total=len(inventory),
        next_cursor=token(end) if not unchanged and end < len(selected) else None,
    )
