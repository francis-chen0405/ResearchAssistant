from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from test_v3_synthesis_review import fixture

from researchassistant.agents import v3_final_run
from researchassistant.contracts.v3_common import fingerprint
from researchassistant.contracts.v3_synthesis import ReviewResponse, StatementReview
from researchassistant.providers.llm import LLMStage
from researchassistant.storage import v3_finalization as final


def test_final_review_success_failure_and_replay(monkeypatch: pytest.MonkeyPatch) -> None:
    data, draft = fixture()
    cp = SimpleNamespace(identity=SimpleNamespace(run_id=UUID(int=1)))
    saved = {}
    monkeypatch.setattr(final, "final_input", lambda _: data)
    monkeypatch.setattr(final, "_saved", lambda cp, owner, spec: saved.get(owner))
    synth = final.final_owner(cp.identity.run_id, LLMStage.SYNTHESIZER, 0)
    reviewer = final.final_owner(cp.identity.run_id, LLMStage.REVIEWER, 0)
    assert final.final_result(cp) == (None, None)
    saved[synth] = draft
    assert final.final_result(cp)[1].status == "unavailable"
    response = ReviewResponse(
        draft_sha256=fingerprint(draft),
        statements=tuple(
            StatementReview(statement_id=i, failed=(), reason="Checked")
            for i in draft.statement_ids
        ),
        global_failures=(),
        reason="Supported",
    )
    saved[reviewer] = response
    assert final.final_result(cp)[1].status == "passed"
    # A failed review authorizes checking the correction slot.
    monkeypatch.setattr(final, "final_enabled", lambda _: True)
    from researchassistant.contracts.v3_transition import FinalSettlement

    cp.rounds = (FinalSettlement.model_construct(),)
    saved[reviewer] = response.model_copy(update={"global_failures": ("causality",)})
    assert final.final_result(cp)[1].status == "failed"
    assert final.final_result(cp) == final.final_result(cp)


def test_final_stage_budget_denial_stops_before_review(monkeypatch: pytest.MonkeyPatch) -> None:
    data, _ = fixture()
    cp = SimpleNamespace(identity=SimpleNamespace(run_id=UUID(int=1)), rounds=())
    monkeypatch.setattr(v3_final_run, "final_enabled", lambda _: True)
    monkeypatch.setattr(v3_final_run, "final_input", lambda _: data)
    monkeypatch.setattr(
        v3_final_run,
        "final_spec",
        lambda *args: SimpleNamespace(artifact=data, output=type(data), binding="bound"),
    )
    monkeypatch.setattr(v3_final_run, "strategy_request", lambda *args: object())
    calls = []

    def denied(*args: Any, **kwargs: Any) -> Any:
        calls.append(kwargs["owner"])
        raise v3_final_run.StrategyFailure("budget")

    monkeypatch.setattr(v3_final_run, "strategy_attempt", denied)
    v3_final_run.run_final_stages(SimpleNamespace(), object(), lambda: cp)
    assert calls == [final.final_owner(cp.identity.run_id, LLMStage.SYNTHESIZER, 0)]


def test_reviewer_budget_denial_stops_without_correction(monkeypatch: pytest.MonkeyPatch) -> None:
    data, _ = fixture()
    cp = SimpleNamespace(identity=SimpleNamespace(run_id=UUID(int=1)), rounds=())
    monkeypatch.setattr(v3_final_run, "final_enabled", lambda _: True)
    monkeypatch.setattr(v3_final_run, "final_input", lambda _: data)
    monkeypatch.setattr(
        v3_final_run,
        "final_spec",
        lambda *args: SimpleNamespace(artifact=data, output=type(data), binding="bound"),
    )
    monkeypatch.setattr(v3_final_run, "strategy_request", lambda *args: object())
    calls = []

    def dispatch(*args: Any, **kwargs: Any) -> None:
        calls.append(kwargs["owner"])
        if len(calls) == 2:
            raise v3_final_run.StrategyFailure("budget")

    monkeypatch.setattr(v3_final_run, "strategy_attempt", dispatch)
    v3_final_run.run_final_stages(SimpleNamespace(), object(), lambda: cp)
    assert calls == [
        final.final_owner(cp.identity.run_id, stage, 0)
        for stage in (LLMStage.SYNTHESIZER, LLMStage.REVIEWER)
    ]


def test_journal_rejects_unbound_final_requests(tmp_path: Path) -> None:
    from uuid import uuid4

    from test_v3_coordinator import admit, next_round, session

    from researchassistant.agents.v3_director import strategy_request
    from researchassistant.providers.v3_budget import BudgetStart, Quote
    from researchassistant.providers.v3_forecast import forecast_stage
    from researchassistant.storage import v3_transactions as journal

    path, run_id = tmp_path / "final-authorization.db", uuid4()
    with session(path, run_id) as (owner, _roles):
        admit(owner, next_round(owner, 1))
        owner.stop("no_path", "Fixture has no further search")
        assert owner.reconcile()
        cp = owner.director.checkpoint()
        stage = LLMStage.SYNTHESIZER
        owner_id = final.final_owner(run_id, stage, 0)
        spec = final.final_spec(cp, stage, owner_id)
        request = strategy_request(
            owner.budget, owner_id, spec.artifact, spec.output, stage, "v3_synthesis_v1.md"
        )
        work = owner.budget.model_work(request, owner=owner_id, round_number=1)
        forecast = forecast_stage(work.identity, work.bound, ())
        for invalid in (
            work.model_copy(update={"owner": uuid4()}),
            work.model_copy(update={"prompt_sha256": "0" * 64}),
            work.model_copy(update={"round_number": 2}),
            work.model_copy(
                update={"bound": work.bound.model_copy(update={"request_sha256": "0" * 64})}
            ),
        ):
            event = BudgetStart(
                run=cp.identity.ref,
                physical_id=uuid4(),
                quote=Quote(work=invalid, forecast=forecast),
            )
            with pytest.raises(ValueError, match="final dispatch differs|final stage requires"):
                journal.append(path, owner.budget.run, event, owner.budget.clock())


@pytest.mark.parametrize("mode", ["passed", "failed", "unknown"])
def test_journal_backed_review_and_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    from uuid import uuid4

    from test_v3_coordinator import admit, next_round, session

    from researchassistant.agents.v3_final_run import run_final_stages
    from researchassistant.contracts.v3_synthesis import (
        CorrectionInput,
        Draft,
        Interpretation,
        Statement,
    )
    from researchassistant.storage.v3_transactions import read_checkpoint

    path, run_id = tmp_path / "final.db", uuid4()
    with session(path, run_id) as (owner, roles):
        original = roles.generate
        calls = []

        def generate(request: Any) -> Any:
            if request.stage == LLMStage.SYNTHESIZER:
                calls.append(request.stage)
                data = request.input_artifact
                if isinstance(data, CorrectionInput):
                    return data.draft
                statements = tuple(
                    Statement(
                        finding_id=f.finding_id,
                        ledger_id=f.ledger_id,
                        source_id=f.source_id,
                        passage_indexes=(0,),
                        relationship=f.relationship,
                        text=f.passages[0].text[:1000],
                        qualifiers=f.qualifiers,
                    )
                    for f in data.findings
                )
                return Draft(
                    statements=statements,
                    gap_ids=data.evidence_status.unresolved_gap_ids,
                    interpretation=Interpretation(
                        finding_ids=tuple(f.finding_id for f in data.findings),
                        text="The available findings leave the broader claim unresolved.",
                    )
                    if data.evidence_status.status != "insufficient"
                    else None,
                )
            if request.stage == LLMStage.REVIEWER:
                calls.append(request.stage)
                if mode == "unknown":
                    raise TimeoutError("unknown transport outcome")
                data = request.input_artifact
                return ReviewResponse(
                    draft_sha256=data.draft_sha256,
                    statements=tuple(
                        StatementReview(
                            statement_id=i, failed=(), reason="Checked against passages"
                        )
                        for i in data.statement_ids
                    ),
                    global_failures=("causality",) if mode == "failed" else (),
                    reason="Checked scope and caveats",
                )
            return original(request)

        monkeypatch.setattr(roles, "generate", generate)
        admit(owner, next_round(owner, 1))
        owner.stop("no_path", "Fixture has no further search")
        assert owner.reconcile()
        run_final_stages(owner.budget, roles, owner.director.checkpoint)
        run_final_stages(owner.budget, roles, owner.director.checkpoint)
        order = owner.release()
        expected = [LLMStage.SYNTHESIZER, LLMStage.REVIEWER]
        if mode == "failed":
            expected *= 2
        assert calls == expected
        assert (
            order.review_status
            == {"passed": "passed", "failed": "failed", "unknown": "unavailable"}[mode]
        )
        assert ("## Answer" in order.publication.text) == (mode == "passed")
        assert ("## Limited result" in order.publication.text) == (mode != "passed")
        assert order.publication.policy == "researchassistant-v3-release-v2"
    assert read_checkpoint(path, run_id).release == order
    if mode == "passed":
        import sqlite3

        from researchassistant.contracts.research_policy import canonical_v2_artifact_json
        from researchassistant.contracts.v3_common import digest

        forged = order.model_copy(update={"review_status": "failed"})
        payload = canonical_v2_artifact_json(forged)
        with sqlite3.connect(path) as conn:
            trigger = conn.execute(
                "SELECT sql FROM sqlite_master WHERE name='v3_journal_immutable_update'"
            ).fetchone()[0]
            conn.execute("DROP TRIGGER v3_journal_immutable_update")
            conn.execute(
                "UPDATE v3_journal SET payload_json=?,payload_sha256=? "
                "WHERE artifact_key='release'",
                (payload, digest(payload)),
            )
            conn.execute(trigger)
        with pytest.raises(ValueError, match="publication differs"):
            read_checkpoint(path, run_id)
