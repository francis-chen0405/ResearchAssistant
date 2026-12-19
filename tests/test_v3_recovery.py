"""Recovery locations are bounded and must occur exactly in saved observations."""

from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from test_v3_budget import owner, service
from test_v3_handoffs import NOW, sample

from researchassistant.agents.v3_capture import capture_source
from researchassistant.agents.v3_recovery import bind_replacement, recover_capture
from researchassistant.contracts.scraping import ScrapeRequest
from researchassistant.contracts.v3_actions import Action, Assignment, mapped_passages
from researchassistant.contracts.v3_capture import CaptureInput, CapturePolicy
from researchassistant.contracts.v3_common import digest, fingerprint
from researchassistant.contracts.v3_recovery import RecoveryBinding, RecoveryLocation, RecoveryPlan
from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
from researchassistant.providers.config import CaptureConfig
from researchassistant.providers.v3_budget import Plan
from researchassistant.storage.v3_recovery import _contains_url, validate_recovery
from researchassistant.storage.v3_transactions import append, read_checkpoint


def location(url: str) -> RecoveryLocation:
    return RecoveryLocation(
        request=CaptureInput(
            policy=CapturePolicy.for_claim("Exact Claim"),
            url=url,
            timeout_seconds=10,
            provider="fixture",
            provider_version="1",
            max_pdf_bytes=100,
            max_html_bytes=100,
            max_redirects=1,
        ),
        observation_sha256=digest("observation"),
        permitted=True,
    )


def test_location_bounds_and_exact_observation(tmp_path: Path) -> None:
    assert _contains_url({"urls": ["https://example.org/a"]}, "https://example.org/a")
    assert not _contains_url({"urls": ["https://example.org/ab"]}, "https://example.org/a")
    with pytest.raises(ValueError):
        location("file:///secret")
    with owner(tmp_path / "recovery.db") as budget:
        history, _, _ = sample(budget.run)
        kwargs = dict(
            run=budget.run.ref,
            parent_id=history.actions[0].action_id,
            work_id="work",
            initial_work_key="initial",
            initial_url="https://example.org/initial",
        )
        with pytest.raises(ValueError):
            RecoveryPlan(**kwargs, alternatives=(location("https://example.org/a"),) * 2)
        with pytest.raises(ValueError):
            RecoveryPlan(
                **kwargs, alternatives=tuple(location(f"https://example.org/{i}") for i in range(3))
            )
        plan = RecoveryPlan(**kwargs, alternatives=(location("https://example.org/a"),))
        replay = SimpleNamespace(events={"plan": plan}, ref=budget.run.ref, history=history)
        with pytest.raises(ValueError, match="saved observation"):
            validate_recovery(replay, plan)


def test_recovery_restart_and_binding(tmp_path: Path) -> None:
    path = tmp_path / "end-to-end.db"
    run_id = uuid4()
    alternate = "https://example.org/full"
    calls: list[str] = []

    def fetch(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        calls.append(url)
        body = (
            f'<p>Short original. <a href="{alternate}">Full report</a></p>'
            if url.endswith("/initial")
            else (
                "<p>This fuller report contains several additional observations about "
                "the study and its measured outcome.</p>"
            )
        )
        return httpx.Response(200, headers={"content-type": "text/html"}, text=body)

    adapter = WigoloAcquisitionAdapter(
        CaptureConfig(provider_name="fixture"),
        source_client=httpx.Client(transport=httpx.MockTransport(fetch)),
        host_resolver=lambda _: ("93.184.216.34",),
    )
    first_request = ScrapeRequest(url="https://example.org/initial", timeout_seconds=10)
    next_request = ScrapeRequest(url=alternate, timeout_seconds=10)
    with owner(path, run_id=run_id) as budget:
        history, template, _ = sample(budget.run)
        for event in (*history.gaps, *history.actions):
            append(path, budget.run, event, NOW)
        original = service("capture")
        original = original.model_copy(
            update={
                "owner": history.actions[0].action_id,
                "bound": original.bound.model_copy(
                    update={
                        "request_sha256": fingerprint(
                            adapter.capture_input(first_request, "Exact Claim")
                        )
                    }
                ),
            }
        )
        budget.choose((Plan(priority="capture", steps=(original,)),), plan_id=uuid4())
        first = capture_source(budget, original, adapter, first_request)
        assert first.capture
        state = read_checkpoint(path, run_id)
        finish = next(f for f in state.budget.finishes if f.capture == first.capture)
        inputs = adapter.capture_input(next_request, "Exact Claim")
        plan = RecoveryPlan(
            run=budget.run.ref,
            parent_id=history.actions[0].action_id,
            work_id=template.source.work_id,
            initial_work_key=original.key,
            initial_url=first_request.url,
            alternatives=(
                RecoveryLocation(
                    request=inputs, observation_sha256=fingerprint(finish), permitted=True
                ),
            ),
        )
        action = Action.model_validate(
            history.actions[0].model_copy(
                update={
                    "action_id": uuid4(),
                    "kind": "recovery",
                    "parent_id": history.actions[0].action_id,
                    "authorized_by": "rules",
                    "reason": "access",
                    "input_sha256": fingerprint(inputs),
                }
            )
        )
        recovery = original.model_copy(
            update={
                "owner": action.action_id,
                "bound": original.bound.model_copy(update={"request_sha256": fingerprint(inputs)}),
            }
        )
        budget.choose((Plan(priority="capture", steps=(recovery,)),), plan_id=uuid4())
        second = recover_capture(budget, plan, action, recovery, adapter, next_request)
        assert (
            second.capture
            and second.capture.snapshot.word_count > first.capture.snapshot.word_count
        )
        source = template.source.model_copy(
            update={
                "snapshot_id": second.capture.snapshot.snapshot_id,
                "snapshot_sha256": second.capture.snapshot.snapshot_sha256,
            }
        )
        assignment = Assignment.model_validate(
            template.model_copy(
                update={
                    "source": source,
                    "origin_ids": (history.actions[0].action_id, action.action_id),
                    "snapshot": second.capture.snapshot,
                    "selected": mapped_passages(second.capture.snapshot),
                }
            )
        )
        with pytest.raises(ValueError, match="fuller capture"):
            append(path, budget.run, assignment, NOW)
        binding = RecoveryBinding(
            run=budget.run.ref,
            work_id=plan.work_id,
            recovery_action_id=action.action_id,
            previous_snapshot_id=first.capture.snapshot.snapshot_id,
            replacement_snapshot_id=second.capture.snapshot.snapshot_id,
        )
        bind_replacement(budget, binding)
    with owner(path, run_id=run_id) as budget:
        resumed = recover_capture(budget, plan, action, recovery, adapter, next_request)
        assert resumed == second
        append(path, budget.run, assignment, NOW)
        cp = read_checkpoint(path, run_id)
        assert cp.recoveries == (plan, binding)
        assert cp.assignments[0].snapshot == second.capture.snapshot
        assert len(cp.budget.finishes) == 2
        assert len(calls) == 2
