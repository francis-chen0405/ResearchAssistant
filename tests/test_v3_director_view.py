"""Director inputs use settled checkpoint evidence and a hard input bound."""

from pathlib import Path

from test_v3_handoffs import settle
from test_v3_restart import finish, prepare

from researchassistant.agents.v3_director_view import (
    MAX_VIEW_BYTES,
    assessed_sources,
    build_director_view,
)
from researchassistant.storage.v3_transactions import read_checkpoint


def test_checkpoint_observations_count_sources_once(tmp_path: Path) -> None:
    path = tmp_path / "journal.sqlite"
    identity, assigned, extracted = prepare(path)
    finish(path, identity, settle(extracted.groups[0]))
    partial = read_checkpoint(path, identity.run_id)
    assert assessed_sources(partial) == ()
    finish(path, identity, settle(extracted.groups[1]))
    state = read_checkpoint(path, identity.run_id)
    view = build_director_view(state)
    assert assessed_sources(state) == (assigned.source.source_id,)
    assert len(view.observations) == 8
    assert all(o.new for o in view.observations)
    assert view.exact_claim == identity.raw_claim
    assert all(
        not o.new
        for o in build_director_view(
            state, previous_sources=(assigned.source.source_id,)
        ).observations
    )


def test_bounded_and_separates_leads(tmp_path: Path) -> None:
    path = tmp_path / "journal.sqlite"
    identity, _, _ = prepare(path)
    state = read_checkpoint(path, identity.run_id)
    view = build_director_view(state, leads=("x" * 20000, "useful lead"))
    assert len(view.model_dump_json().encode()) <= MAX_VIEW_BYTES
    assert view.leads == ("useful lead",)
    assert dict(view.omitted)["leads"] == 1
    assert not view.observations
