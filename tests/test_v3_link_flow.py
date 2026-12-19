from concurrent.futures import Future
from types import SimpleNamespace
from uuid import uuid4

import pytest
from researchassistant.research.v3_link_flow import pursue


def test_pursuit_uses_coordinator_and_deduplicates_owned_actions():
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


def test_exact_graph_and_foreign_extension_rejected_before_work():
    parent = SimpleNamespace(source_id=uuid4())
    with pytest.raises(ValueError):
        pursue(None, None, parent, {}, relation="exact")
    with pytest.raises(ValueError):
        pursue(None, None, parent, {}, extension=SimpleNamespace(parent=object()))
