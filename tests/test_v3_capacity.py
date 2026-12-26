from pathlib import Path
from uuid import uuid4

import pytest
from test_v3_coordinator import capacity as fixture_capacity
from test_v3_coordinator import session

from researchassistant.research.v3_capacity import MissingCapacityBound, capacity, opportunities


def test_capacity_requires_downstream_owner_bounds(tmp_path: Path) -> None:
    with session(tmp_path / "run.db", uuid4()) as (coordinator, _):
        cp = coordinator.director.checkpoint()
        with pytest.raises(MissingCapacityBound):
            capacity(coordinator.budget, cp, scout_bound=None, capture_bound=None)
        template = fixture_capacity(coordinator.budget, 1)
        template = template.model_copy(
            update={"capture": template.capture.model_copy(update={"round_number": 1})}
        )
        result = capacity(
            coordinator.budget,
            cp,
            scout_bound=lambda cp, n: template.scout,
            capture_bound=lambda cp, n: template.capture,
        )
        assert result.available == min(60, cp.identity.settings.round_limits.survivors_per_run)
        assert result.extraction.stage == "extractor"
        assert result.analysis.stage == "analyst"
        with pytest.raises(ValueError):
            capacity(
                coordinator.budget,
                cp,
                scout_bound=lambda cp, n: template.capture,
                capture_bound=lambda cp, n: template.capture,
            )


def test_opportunities_do_not_invent_frontier(tmp_path: Path) -> None:
    with session(tmp_path / "run.db", uuid4()) as (coordinator, _):
        cp = coordinator.director.checkpoint()
        result = opportunities(cp, affordable=False)
        assert not result.started
        assert not result.transition
        assert not result.affordable
        assert not result.pending
        assert not result.leads


def test_bounded_model_template_checks_concrete_request(tmp_path: Path) -> None:
    from researchassistant.research.v3_capacity import bounded_model_template, check_model_template

    with session(tmp_path / "run.db", uuid4()) as (coordinator, _):
        work = fixture_capacity(coordinator.budget, 1).scout
        allowed = work.bound.input_tokens + 128
        template = bounded_model_template(work, max_serialized_input_bytes=allowed)
        check_model_template(template, work)
        assert template.bound.input_tokens == allowed
        with pytest.raises(ValueError):
            bounded_model_template(work, max_serialized_input_bytes=work.bound.input_tokens - 1)
        larger = bounded_model_template(work, max_serialized_input_bytes=allowed + 1)
        with pytest.raises(ValueError):
            check_model_template(template, larger)
        with pytest.raises(ValueError):
            check_model_template(template, work.model_copy(update={"size": template.size + 1}))


def test_capture_work_binds_real_local_input(tmp_path: Path) -> None:
    from test_v3_handoffs import sample

    from researchassistant.contracts.scraping import ScrapeRequest
    from researchassistant.contracts.v3_common import fingerprint
    from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
    from researchassistant.providers.config import WigoloConfig
    from researchassistant.research.v3_capacity import capture_work

    with session(tmp_path / "run.db", uuid4()) as (coordinator, _):
        budget = coordinator.budget
        action = sample(budget.run)[0].actions[0]
        adapter = WigoloAcquisitionAdapter(WigoloConfig())
        request = ScrapeRequest(url="https://example.org/first", timeout_seconds=10)
        work = capture_work(budget, adapter, action, 2, request)
        assert work.bound.request_sha256 == fingerprint(
            adapter.capture_input(request, budget.run.raw_claim)
        )
        assert work.bound.basis == "documented_free"
        assert work.owner == action.action_id and work.index == 2
        changed = request.model_copy(update={"url": "https://example.org/second"})
        assert (
            capture_work(budget, adapter, action, 2, changed).bound.request_sha256
            != work.bound.request_sha256
        )
        with pytest.raises(ValueError):
            capture_work(budget, object(), action, 2, request)


def test_scout_minimum_uses_real_route_and_is_single_candidate(tmp_path: Path) -> None:
    from researchassistant.research.v3_capacity import scout_minimum

    with session(tmp_path / "run.db", uuid4()) as (coordinator, _):
        result = scout_minimum(coordinator.budget, coordinator.director.checkpoint(), 1)
        assert result.stage == "scout"
        assert result.size == 1
        assert result.bound.input_tokens > 1000
