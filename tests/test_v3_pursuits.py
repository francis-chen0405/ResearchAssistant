"""Shared pursuit counts are decisions about distinct works, never page counts."""

from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from test_v3_handoffs import run, sample

from researchassistant.contracts.v3_actions import Assignment
from researchassistant.contracts.v3_pursuit import Lead, Pursuit, Target
from researchassistant.contracts.v3_transition import ExpansionGrant
from researchassistant.storage.v3_checkpoint import Replay


def parent(r: Replay, n: int, origin: Pursuit | None = None) -> Assignment:
    history, a, _ = sample(r.identity)
    for event in (*history.gaps, history.actions[0]):
        if event not in r.events.values():
            r.apply(event)
    ref = a.source.model_copy(update={"work_id": f"work{n}"})
    a = a.model_copy(
        update={
            "source": ref,
            "origin_ids": ((origin.action if origin else history.actions[0]).action_id,),
            "snapshot": a.snapshot.model_copy(update={"source_url": f"https://example.org/{n}"}),
        }
    )
    r.apply(a)
    return a


def nominate(
    r: Replay, a: Assignment, n: int, relation: str = "cited", grant: bool = False
) -> Pursuit:
    lead = Lead(parent=a.source, target=Target(url=f"https://example.org/{n}"), relation=relation)
    review = None
    if grant:
        review = uuid4()
        # Supply the already validated grant to exercise the replay ledger independently.
        r.events["ExpansionGrant"] = ExpansionGrant(
            review_id=review,
            parent_id=a.origin_ids[0],
            direction=a.direction,
            kind="citation",
            target_sha256=lead.key,
            depth=2,
        )
    decision = r.visits.decide(r, lead, review)
    r.apply(decision)
    if decision.action:
        r.apply(decision.action)
    return decision


def test_distinct_limits() -> None:
    r = Replay(run())
    for n in range(7):
        a = parent(r, n)
        for j in range(4):
            p = nominate(r, a, 100 + n * 10 + j, ("citing", "cited", "related", "cited")[j])
            assert p.status == ("accepted" if n < 6 and j < 3 else "quota")
        for j in range(3):
            p = nominate(r, a, 100 + n * 10 + j, "original")
            assert p.debit == (j < 2)
            assert p.status == ("quota" if j == 2 else "duplicate" if n < 6 else "accepted")
    assert len(r.visits.seeds) == 6
    assert sum(k == "citation" for _, k, _ in r.visits.debits) == 18


def test_cycle_and_single_generation() -> None:
    r = Replay(run())
    a = parent(r, 1)
    first = nominate(r, a, 2)
    b = parent(r, 2, first)
    assert nominate(r, b, 1).status == "duplicate"
    assert nominate(r, b, 3).status == "depth"
    second = nominate(r, b, 4, grant=True)
    assert second.action and second.depth == 2
    c = parent(r, 4, second)
    assert nominate(r, c, 5).status == "depth"
    assert nominate(r, b, 6).status == "depth"


def test_alias_conflict_and_replay_guard() -> None:
    r = Replay(run())
    a = parent(r, 1)
    target = Target(url="https://example.org/report", doi="10.1234/A", openalex="W42")
    lead = Lead(parent=a.source, target=target, relation="cited")
    p = r.visits.decide(r, lead)
    with pytest.raises(ValueError, match="changed pursuit"):
        r.visits.apply(r, p.model_copy(update={"debit": False}))
    r.apply(p)
    for t in (
        Target(url=target.url),
        Target(url="https://doi.org/10.1234/a"),
        Target(openalex="W42", doi=target.doi),
    ):
        assert r.visits.resolve(t) == p.work_id
    with pytest.raises(ValueError, match="conflict"):
        r.visits.resolve(Target(url=target.url, doi="10.1234/b"))


def test_conflicting_bridge_is_recorded_without_merging_and_replays() -> None:
    from researchassistant.storage.v3_pursuits import AliasConflict

    r = Replay(run())
    a = parent(r, 1)
    first = Target(doi="10.1234/first")
    second = Target(openalex="W42")
    r.visits.remember(first, "first", 1)
    r.visits.remember(second, "second", 1)
    lead = Lead(
        parent=a.source, target=Target(doi=first.doi, openalex=second.openalex), relation="cited"
    )
    with pytest.raises(AliasConflict, match="ambiguous alias bridge"):
        r.visits.resolve(lead.target)
    before = r.visits.aliases.copy()
    decision = r.visits.decide(r, lead)
    assert decision.status == "unresolved" and decision.reason == "alias_conflict"
    assert not decision.action and not decision.debit
    r.visits.apply(r, decision)
    assert r.visits.aliases == before
    with pytest.raises(ValueError, match="changed pursuit"):
        r.visits.apply(r, decision.model_copy(update={"reason": None}))
    legacy = r.visits.decide(r, lead, policy="v3-pursuit-1")
    assert legacy.reason is None
    r.visits.apply(r, legacy)
    assert nominate(r, a, 77).status == "accepted"


def test_conflicting_stable_identifiers_are_recorded() -> None:
    r = Replay(run())
    a = parent(r, 1)
    r.visits.remember(Target(url="https://example.org/work", doi="10.1234/first"), "first", 1)
    lead = Lead(
        parent=a.source,
        target=Target(url="https://example.org/work", doi="10.1234/second"),
        relation="cited",
    )
    decision = r.visits.decide(r, lead)
    assert decision.status == "unresolved" and decision.reason == "alias_conflict"
    r.visits.apply(r, decision)
    assert r.visits.aliases["doi:10.1234/first"] == "first"
    assert "doi:10.1234/second" not in r.visits.aliases


def test_lookup_resolution_skips_late_alias_conflict(monkeypatch: pytest.MonkeyPatch) -> None:
    from contextlib import contextmanager
    from types import SimpleNamespace

    from researchassistant.contracts.v3_lookup import LookupSkip
    from researchassistant.research import v3_lookups

    r = Replay(run())
    a = parent(r, 1)
    target = Target(openalex="W42", semantic_scholar="a" * 40)
    p = r.visits.decide(r, Lead(parent=a.source, target=target, relation="cited"))
    assert p.status == "missing_identity"
    r.events["pursuit/" + p.lead.key] = p
    other = r.visits.decide(
        r, Lead(parent=a.source, target=Target(openalex="W43"), relation="cited")
    )
    r.visits.remember(Target(openalex="W42"), "first", 1)
    r.visits.remember(Target(semantic_scholar="a" * 40), "second", 1)
    parsed = SimpleNamespace(intent=SimpleNamespace(lookup=SimpleNamespace(relation="cited")))
    budget = SimpleNamespace(path=None, run=r.identity, clock=lambda: 1)
    skips = []
    resolved = []

    @contextmanager
    def transaction(*args: object) -> Iterator[tuple[None, Replay]]:
        yield None, r

    def publish(conn: object, replay: Replay, event: LookupSkip, now: object) -> None:
        replay.apply(event)
        skips.append(event)

    def lookup(
        b: object, parent: object, seed: Target, *args: object, **kwargs: object
    ) -> LookupSkip:
        resolved.append(seed)
        return LookupSkip(parent=a.source, relation="exact", status="unavailable")

    monkeypatch.setattr(
        v3_lookups.journal, "read_checkpoint", lambda *a: SimpleNamespace(lookups=(parsed,))
    )
    monkeypatch.setattr(v3_lookups.journal, "budget_transaction", transaction)
    monkeypatch.setattr(v3_lookups.journal, "publish", publish)
    monkeypatch.setattr(v3_lookups, "accept", lambda *a: (p, other))
    monkeypatch.setattr(v3_lookups, "lookup", lookup)
    assert v3_lookups.resolve_links(budget, parsed, {}) == (p, other)
    assert len(skips) == 1 and skips[0].status == "alias_conflict"
    assert skips[0].target == target and resolved == [other.target]
    assert r.visits.aliases["openalex:W42"] == "first"
    assert r.visits.aliases["semantic_scholar:" + "a" * 40] == "second"


@pytest.mark.parametrize("resume_grant", [False, True])
def test_concrete_director_grant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, resume_grant: bool
) -> None:
    """Use the ordinary Planner, review worker, grant and saved action history."""
    from concurrent.futures import Future
    from types import SimpleNamespace

    import httpx
    from test_v3_coordinator import capacity, next_round, session

    from researchassistant.agents.v3_analysis import analyst_template
    from researchassistant.agents.v3_capture import capture_source
    from researchassistant.agents.v3_passages import prepare_source
    from researchassistant.contracts.model_contracts import DiscoveryProvider
    from researchassistant.contracts.scraping import ScrapeRequest
    from researchassistant.contracts.v3_actions import SourceRef
    from researchassistant.contracts.v3_common import fingerprint
    from researchassistant.contracts.v3_director import DirectorDecision, Opportunities
    from researchassistant.contracts.v3_transition import ActionDone, SearchAction
    from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
    from researchassistant.providers.config import CaptureConfig
    from researchassistant.providers.llm import LLMRequest
    from researchassistant.research.v3_link_flow import consume_extension, extension_pending
    from researchassistant.storage.v3_checkpoint import Checkpoint

    with session(tmp_path / "grant.db", uuid4()) as (coordinator, roles):
        opened = next_round(coordinator, 1)
        b = coordinator.budget
        action = opened.searches[0].action
        html = "".join(
            f'<p>According to <a href="https://example.org/{i}">the study</a>, '
            f"Exact Claim measured a {i}% effect during the study period in comparable groups. "
            "All participating sites recorded comparable observations and limitations.</p>"
            for i in range(1, 9)
        )
        adapter = WigoloAcquisitionAdapter(
            CaptureConfig(provider_name="fixture"),
            source_client=httpx.Client(
                transport=httpx.MockTransport(
                    lambda _: httpx.Response(200, headers={"content-type": "text/html"}, text=html)
                )
            ),
            host_resolver=lambda _: ("93.184.216.34",),
        )
        request = ScrapeRequest(url="https://example.org/report", timeout_seconds=10)
        base = capacity(b, 1).capture
        work = base.model_copy(
            update={
                "owner": action.action_id,
                "round_number": 1,
                "bound": base.bound.model_copy(
                    update={
                        "request_sha256": fingerprint(
                            adapter.capture_input(request, b.run.raw_claim)
                        )
                    }
                ),
            }
        )
        snapshot = capture_source(b, work, adapter, request).capture.snapshot
        ref = SourceRef(
            run=b.run.ref,
            source_id=uuid4(),
            work_id="report",
            snapshot_id=snapshot.snapshot_id,
            snapshot_sha256=snapshot.snapshot_sha256,
        )
        prepare_source(b, ref, (action.action_id,), analyst_template(b, ref, 1))
        links = coordinator.investigate(ref.source_id)
        extras = [p.lead for p in links if p.status == "quota" and p.relation == "cited"]
        first = extras[0]

        def grant(request: LLMRequest) -> DirectorDecision:
            assert first.key in request.input_artifact.eligible_ids
            return DirectorDecision(
                sufficient=False,
                priorities=(),
                strategy="Check this work",
                intent="continue",
                stop_reason=None,
                override_id=first.key,
                justification="Specific work",
                extension="citation",
            )

        monkeypatch.setattr(roles, "generate", grant)
        assert coordinator.director.update().result().authorization
        with pytest.raises(ValueError):
            coordinator.register_link(extras[1])
        if resume_grant:
            approved = coordinator.register_link(first)
            assert approved.grant and approved.action and approved.depth == 1
            with pytest.raises(ValueError):
                coordinator.register_link(extras[1])
        calls = []

        def finish(pursuit: Pursuit) -> tuple:
            calls.append(pursuit.action.action_id)
            coordinator.complete(ActionDone(action_id=pursuit.action.action_id, outcome="empty"))
            return ()

        source_owner = SimpleNamespace(process_link=finish)
        assert extension_pending(coordinator)
        page = Future()
        page.set_result(None)

        def ready(search: SearchAction, _: object) -> Future:
            coordinator.pages[search.action.action_id] = page
            return page

        monkeypatch.setattr(coordinator, "page", ready)
        previous = coordinator.director.opportunities

        def frontier(cp: Checkpoint) -> Opportunities:
            current = previous(cp)
            if any(
                isinstance(e, ActionDone) and e.action_id == action.action_id for e in cp.rounds
            ):
                return current.model_copy(update={"productive": False})
            return current

        coordinator.director.opportunities = frontier
        coordinator.drive(
            lambda cp: capacity(b, 2),
            {DiscoveryProvider.EXA: None},
            lambda search, _: ActionDone(action_id=search.action.action_id, outcome="empty"),
            linked_sources=source_owner,
        )
        assert not extension_pending(coordinator)
        assert consume_extension(coordinator, source_owner) == ()
        approved = next(p for p in coordinator.director.checkpoint().pursuits if p.grant)
        assert approved.action and approved.depth == 1
        assert calls == [approved.action.action_id]
        assert (
            sum(isinstance(e, ExpansionGrant) for e in coordinator.director.checkpoint().rounds)
            == 1
        )


def test_captured_document_bridges_two_provisional_discoveries() -> None:
    from test_v3_ncbi import POLICY, TARGET, XML

    from researchassistant.contracts.v3_capture import DocumentProvenance, MappedSnapshot
    from researchassistant.providers.v3_ncbi import parse_pubmed
    from researchassistant.storage.v3_pursuits import AliasConflict
    from researchassistant.storage.v3_transactions import ActiveSnapshot

    replay = Replay(run())
    for seed in (Target(doi=TARGET.doi), Target(pmcid=TARGET.pmcid)):
        replay.visits.remember(seed, seed.aliases[0], 0)
    doc = parse_pubmed(XML, TARGET, POLICY).document
    assert doc is not None
    provenance = DocumentProvenance(
        doi=TARGET.doi, pmcid=TARGET.pmcid, access="abstract_only", route="pubmed"
    )
    mapping = doc.mapping.model_copy(update={"document": provenance})
    snapshot = MappedSnapshot.model_construct(
        source_url="https://pmc.ncbi.nlm.nih.gov/articles/PMC456/", mapping=mapping
    )
    saved = ActiveSnapshot(replay)
    with pytest.raises(AliasConflict):
        saved.capture_matches(snapshot)
    assert saved.matches(Target(doi=TARGET.doi)) == []
