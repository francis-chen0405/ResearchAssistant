from concurrent.futures import Future
from types import SimpleNamespace
from uuid import uuid4

import pytest

from researchassistant.contracts.v3_findings import Pointer
from researchassistant.contracts.v3_pursuit import Target
from researchassistant.research.v3_link_flow import _resolve_attributed_doi, pursue


def test_pursuit_uses_coordinator_and_deduplicates_owned_actions() -> None:
    parent = SimpleNamespace(source_id=uuid4())
    action = SimpleNamespace(action_id=uuid4())
    accepted = SimpleNamespace(parent=parent, status="accepted", action=action)
    rejected = SimpleNamespace(parent=parent, status="disabled", action=None)
    future = Future()
    future.set_result((accepted, rejected))
    calls = []
    owner = SimpleNamespace(
        investigate=lambda source_id: (accepted,),
        expand=lambda p, r, c: future,
        director=SimpleNamespace(checkpoint=lambda: SimpleNamespace(pursuits=(accepted,))),
    )
    sources = SimpleNamespace(process_link=lambda item: calls.append(item) or (uuid4(),))
    assert len(pursue(owner, sources, parent, {}, relation="cited")) == 1
    assert calls == [accepted]


def test_exact_graph_and_foreign_extension_rejected_before_work() -> None:
    parent = SimpleNamespace(source_id=uuid4())
    with pytest.raises(ValueError):
        pursue(None, None, parent, {}, relation="exact")
    with pytest.raises(ValueError):
        pursue(None, None, parent, {}, extension=SimpleNamespace(parent=object()))


def test_crossref_resolves_only_owned_attributed_doi(monkeypatch: pytest.MonkeyPatch) -> None:
    from researchassistant.research import v3_lookups

    parent = SimpleNamespace(source_id=uuid4())
    target = Target(doi="10.1234/original")
    action = SimpleNamespace(action_id=uuid4())
    pursuit = SimpleNamespace(
        parent=parent,
        relation="original",
        lookup_id=None,
        grant=None,
        depth=1,
        status="accepted",
        action=action,
        target=target,
        sentence_id=3,
    )
    extraction = SimpleNamespace(
        source=parent,
        candidates=(
            SimpleNamespace(
                pointers=(
                    Pointer(sentence_id=3, literal="https://doi.org/10.1234/original", kind="link"),
                )
            ),
        ),
    )
    permissions = SimpleNamespace(
        original_source_tracing_enabled=True, citation_providers=("crossref",)
    )
    cp = SimpleNamespace(
        identity=SimpleNamespace(settings=SimpleNamespace(expansion_permissions=permissions)),
        extractions=(extraction,),
        pursuits=(pursuit,),
        rounds=(),
    )
    budget = object()
    owner = SimpleNamespace(budget=budget, director=SimpleNamespace(checkpoint=lambda: cp))
    calls = []
    monkeypatch.setattr(v3_lookups, "lookup", lambda *a, **k: calls.append((a, k)))
    _resolve_attributed_doi(owner, parent, {}, None)
    assert calls == [((budget, parent, target, "exact", {}), {"client": None})]
    calls.clear()
    pursuit.sentence_id = 4
    _resolve_attributed_doi(owner, parent, {}, None)
    assert not calls
    pursuit.sentence_id = 3
    permissions.original_source_tracing_enabled = False
    _resolve_attributed_doi(owner, parent, {}, None)
    assert not calls
