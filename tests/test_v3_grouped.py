"""Mapped evidence through the real scheduler and journal with fake model output."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from time import perf_counter
from typing import Any
from uuid import uuid4

import pytest
from pydantic import BaseModel
from test_v3_budget import owner
from test_v3_findings import Responses, outcome, proposals, report
from test_v3_handoffs import NOW

from researchassistant.agents.v2_deep_analysis import analyze_v3_sources
from researchassistant.agents.v3_analysis import prepare_groups
from researchassistant.agents.v3_extraction import extract
from researchassistant.agents.v3_group_workers import run_group
from researchassistant.contracts.v3_analysis import AnalysisResponse
from researchassistant.contracts.v3_evidence import (
    Admission,
    Assessment,
    FinalOrder,
    Ranking,
    Withheld,
)
from researchassistant.contracts.v3_findings import FindingsResponse
from researchassistant.evidence.v3_admission import (
    FindingPolicy,
    contextual_text,
    normalize_limitations,
    unsafe,
)
from researchassistant.providers.llm import LLMRequest, LLMStage
from researchassistant.storage.v3_projection import validated
from researchassistant.storage.v3_transactions import append, read_checkpoint


def judgment(fid: str) -> dict[str, Any]:
    return dict(
        finding_id=fid,
        statement="The study measured a change across sites.",
        relationship="challenges",
        limitations=[],
        addressed_gap_ids=[],
        axes=dict(
            entailment=5, evidence_quality=4, relevance=5, directness=4, quotation_usefulness=4
        ),
        review=dict(claim_fit=4, basis="outcome", methodology=["Comparable baseline groups."]),
    )


def test_front_matter_title_does_not_imply_external_attribution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    title = "Exact Claim Study"
    html = f"<h1>{title}</h1>" + "".join(
        f"<h2>Results {i}</h2><p>Exact Claim measured a {i}% effect in Zürich across the "
        "participating sites during the complete study period, with researchers observing "
        + "comparable groups and carefully recording outcomes for all participants. " * 21
        + "</p>"
        for i in range(1, 13)
    )
    with report(tmp_path / "title.db", monkeypatch, uuid4(), html=html) as (_, assignment):
        from researchassistant.contracts.v3_actions import mapped_passages

        assignment = assignment.model_copy(update={"admission_policy": "front_matter_v1"})
        title_span = next(
            p for p in mapped_passages(assignment.snapshot, subdivide=True) if p.text == title
        )
        if title_span not in assignment.selected:
            receipt = assignment.retrieval
            window = receipt.windows[0]
            window = window.model_copy(
                update={
                    "sentence_ids": tuple(sorted((*window.sentence_ids, title_span.sentence_id)))
                }
            )
            assignment = assignment.model_copy(
                update={
                    "selected": tuple(
                        sorted((*assignment.selected, title_span), key=lambda p: p.start)
                    ),
                    "retrieval": receipt.model_copy(
                        update={"windows": (window, *receipt.windows[1:])}
                    ),
                }
            )
        item = proposals(assignment)[0]
        item["pointers"] = [dict(sentence_id=title_span.sentence_id, literal=title, kind="title")]
        extraction = outcome(assignment, [item]).result
        policy = FindingPolicy(assignment, extraction)
        assessment = Assessment.model_validate_json(json.dumps(judgment(extraction.finding_ids[0])))
        assert policy.decide(assessment).state == "admitted"
        candidate = extraction.candidates[0]
        assert unsafe(candidate, assessment) == "unverified_attribution"
        footnote = candidate.pointers[0].model_copy(update={"kind": "footnote"})
        assert (
            unsafe(
                candidate.model_copy(update={"pointers": (footnote,)}),
                assessment,
                document_titles=frozenset({title}),
            )
            == "unverified_attribution"
        )


def current_prompts(monkeypatch: pytest.MonkeyPatch) -> None:
    from test_v3_execution_settings import settings

    from researchassistant.research.v3_settings import packaged_prompt_identities

    monkeypatch.setattr(
        "test_v3_findings.settings",
        lambda: settings().model_copy(update={"prompts": packaged_prompt_identities()}),
    )


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("qualification", None),
        ("second_qualification", None),
        ("attribution", "unverified_attribution"),
        ("causation", "unsupported_causation"),
        ("changed_number", "numeric_mismatch"),
    ],
)
def test_contextual_quote_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str, expected: str | None
) -> None:
    with report(tmp_path / "context.db", monkeypatch, uuid4()) as (_, a):
        item = proposals(a)[0]
        item.update(material=True, contextual=item["primary"])
        if case == "attribution":
            item["pointers"] = [
                {
                    "sentence_id": item["primary"]["sentence_id"],
                    "literal": "Exact Claim",
                    "kind": "title",
                }
            ]
        extraction = outcome(a, [item]).result
        candidate = extraction.candidates[0]
        quote = contextual_text(candidate)
        assert quote
        data = judgment(extraction.finding_ids[0])
        data["statement"] = "The study may indicate a change across sites."
        if case == "causation":
            data["statement"] = "The study may cause a change across sites."
        if case == "changed_number":
            data["statement"] = "The study may indicate a change of 999% across sites."
        wrapper = (
            f"Context: “{quote}”" if case == "second_qualification" else f'Limitation: "{quote}"'
        )
        data["limitations"] = [wrapper]
        assessment = Assessment.model_validate_json(json.dumps(data))
        assessment = assessment.model_copy(
            update={
                "verification": "v2",
                "limitations": normalize_limitations(candidate, assessment.limitations),
            }
        )
        assert unsafe(candidate, assessment) == expected
        changed = normalize_limitations(candidate, (f'Context: "{quote}" is incorrect.',))
        assert (
            unsafe(candidate, assessment.model_copy(update={"limitations": changed}))
            == "missing_qualification"
        )


@pytest.mark.parametrize("case", ["attribution", "causal_denial", "scope"])
def test_explicit_source_contradictions_are_withheld(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    with report(tmp_path / "contradiction.db", monkeypatch, uuid4()) as (_, a):
        extraction = outcome(a, proposals(a)[:1]).result
        candidate = extraction.candidates[0]
        primary = next(q for q in candidate.quotes if q.role == "primary")
        text = {
            "attribution": "Smith reported that exposure increased mortality.",
            "causal_denial": "The study did not demonstrate that exposure caused mortality.",
            "scope": "The study included only adults and was limited to one country.",
        }[case]
        primary = primary.model_copy(
            update={"location": primary.location.model_copy(update={"text": text})}
        )
        candidate = candidate.model_copy(
            update={
                "quotes": (primary,),
                "key": candidate.key.model_copy(update={"kind": "causal"}),
            }
        )
        data = judgment(extraction.finding_ids[0])
        data.update(
            verification="v2",
            statement={
                "attribution": "According to Jones, exposure increased mortality.",
                "causal_denial": "Exposure caused mortality.",
                "scope": "The effect applies to all populations.",
            }[case],
        )
        if case == "attribution":
            data["review"]["basis"] = "attributed"
        assessment = Assessment.model_validate_json(json.dumps(data))
        assert (
            unsafe(candidate, assessment)
            == {
                "attribution": "unverified_attribution",
                "causal_denial": "unsupported_causation",
                "scope": "scope_mismatch",
            }[case]
        )


class Analyst(Responses):
    def generate(self, request: LLMRequest) -> BaseModel:
        if request.stage == LLMStage.EXTRACTOR:
            return super().generate(request)
        self.requests.append(request)
        return AnalysisResponse(
            assessments=[judgment(fid) for fid, _ in request.input_artifact.findings]
        )


@pytest.mark.parametrize("n", [5, 6, 7, 8])
def test_partition_and_group_two_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, n: int
) -> None:
    path = tmp_path / "data.db"
    rid = uuid4()
    with report(path, monkeypatch, rid) as (b, a):
        model = Analyst([FindingsResponse(candidates=proposals(a)[:n])])
        e = extract(b, a, model)
        one, two = prepare_groups(b, a, e)
        assert (len(one.group.members), len(two.group.members)) == ((n + 1) // 2, n // 2)
        assert len(read_checkpoint(path, rid).budget.holds) == 1
        run_group(b, two, model)
        partial = validated(read_checkpoint(path, rid))
        assert partial.pending == (one.group.group_id,)
        assert len(partial.evidence) == n // 2
    with owner(path, run_id=rid) as b:
        state = analyze_v3_sources(b, (a,), lambda: model)
        assert state.completed_sources == (a.source.source_id,)
        assert len(model.requests) == 3
        assert state.schedules[0].work[1].bound.request_sha256 == (
            state.budget.starts[-2].quote.work.bound.request_sha256
        )
        live = validated(state)
        assert live == validated(state, releasing=True)
        assert tuple(v.item.finding_id for v in live.evidence) == e.finding_ids
        assert live.analyzed == (a.source.source_id,)
        assert not state.budget.holds and not live.pending
        assert analyze_v3_sources(b, (a,), lambda: model) == state
        assert len(model.requests) == 3


@pytest.mark.parametrize("retry", [True, False])
def test_shared_calls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, retry: bool) -> None:
    with report(tmp_path / "calls.db", monkeypatch, uuid4()) as (b, a):
        model = Analyst(
            ([FindingsResponse(candidates=[None])] if retry else [])
            + [FindingsResponse(candidates=proposals(a))]
        )
        state = analyze_v3_sources(b, (a,), lambda: model)
        assert len(model.requests) == 3
        projection = validated(state)
        assert len(projection.evidence) == (4 if retry else 8)
        assert len(projection.withheld) == (4 if retry else 0)
        assert all(i.state == "budget_blocked" for i in projection.withheld)
        assert state.budget.balance(f"source/{a.source.source_id}/calls").remaining == 0
        assert not projection.pending and not state.budget.holds


def test_bad_neighbors_and_release(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "bad.db"
    with report(path, monkeypatch, uuid4()) as (b, a):
        model = Responses([FindingsResponse(candidates=proposals(a)[:4])])
        e = extract(b, a, model)
        (task,) = prepare_groups(b, a, e)
        first, second, third, fourth = map(judgment, e.finding_ids)
        third["axes"]["entailment"] = 6
        fourth["review"]["claim_fit"] = 1
        response = AnalysisResponse(
            assessments=[first, second, second, third, fourth, judgment("a" * 64)]
        )
        model.outputs.extend([response, response])
        result = run_group(b, task, model)
        assert [i.reason for i in result.items if isinstance(i, Withheld)] == [
            "duplicate_id",
            "invalid_assessment",
            "low_fit",
        ]
        state = read_checkpoint(path, b.run.run_id)
        assert len(validated(state).evidence) == 1
        order = FinalOrder(
            run=b.run.ref,
            revision=state.live.revision,
            release_sha256="a" * 64,
            rankings=(
                Ranking(
                    direction=a.direction,
                    source=a.source,
                    finding_ids=(e.finding_ids[1],),
                    numerator=4,
                    denominator=1,
                    recommended=True,
                ),
            ),
        )
        with pytest.raises(ValueError, match="unadmitted"):
            append(path, b.run, order, NOW)


def test_analyst_mixed_correction_preserves_siblings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    current_prompts(monkeypatch)
    path = tmp_path / "analyst-repair.db"
    with report(path, monkeypatch, uuid4()) as (b, a):
        model = Responses([FindingsResponse(candidates=proposals(a)[:2])])
        e = extract(b, a, model)
        (task,) = prepare_groups(b, a, e)
        first, second = map(judgment, e.finding_ids)
        broken = {**second, "axes": {**second["axes"], "entailment": 6}}
        changed = {**first, "statement": "A changed statement on retry."}
        model.outputs.extend(
            [
                AnalysisResponse(assessments=[first, broken]),
                AnalysisResponse(assessments=[changed, second]),
            ]
        )
        result = run_group(b, task, model)
        assert all(isinstance(item, Admission) for item in result.items), result
        assert result.items[0].assessment.statement == first["statement"]
        assert len(model.requests) == 3
        assert run_group(b, task, model) == result
        assert len(model.requests) == 3


def test_analyst_retry_denied_keeps_admitted_sibling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    current_prompts(monkeypatch)
    with report(tmp_path / "analyst-cap.db", monkeypatch, uuid4()) as (b, a):
        model = Responses(
            [
                FindingsResponse(candidates=[None]),
                FindingsResponse(candidates=proposals(a)[:2]),
            ]
        )
        e = extract(b, a, model)
        (task,) = prepare_groups(b, a, e)
        first, second = map(judgment, e.finding_ids)
        second["axes"]["entailment"] = 6
        model.outputs.append(AnalysisResponse(assessments=[first, second]))
        result = run_group(b, task, model)
        assert isinstance(result.items[0], Admission)
        assert isinstance(result.items[1], Withheld)
        assert result.items[1].reason == "invalid_assessment"
        assert len(model.requests) == 3
        assert run_group(b, task, model) == result
        assert len(model.requests) == 3


def test_item_policy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with report(tmp_path / "policy.db", monkeypatch, uuid4()) as (_, a):
        items = proposals(a)
        e = outcome(a, items).result
        assert outcome(a, [{}, *items[1:]]).result.finding_ids == e.finding_ids[1:]
        policy = FindingPolicy(a, e)
        import json

        def decide(**changes: Any) -> Admission | Withheld:
            data = judgment(e.finding_ids[0])
            data.update(changes)
            return policy.decide(Assessment.model_validate_json(json.dumps(data)))

        good = decide()
        assert isinstance(good, Admission)
        assert decide(statement="It caused the measured change.").reason == "unsupported_causation"
        assert decide(statement="It changed by 1000%.").reason == "numeric_mismatch"
        assert (
            decide(axes={**judgment(good.finding_id)["axes"], "evidence_quality": 1}).reason
            == "low_quality"
        )
        assert (
            decide(
                review=dict(claim_fit=2, basis="outcome", methodology=[]),
                statement="This study suggests a limited effect.",
            ).placement
            == "qualified_only"
        )
        assert policy.revalidate(good.model_copy(update={"ledger_id": uuid4()})).reason == (
            "binding_mismatch"
        )
        start = perf_counter()
        for _ in range(100):
            assert policy.revalidate(good) == good
        print("100 repeated item checks", perf_counter() - start)


def test_atomic_rollback_and_damaged_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from researchassistant.contracts.v3_evidence import Settlement
    from researchassistant.providers.v3_budget import BudgetFinish
    from researchassistant.storage import v3_transactions
    from researchassistant.storage.v3_checkpoint import Event, Replay
    from researchassistant.storage.v3_projection import read_evidence
    from researchassistant.storage.v3_transactions import Receipt

    path = tmp_path / "atomic.db"
    rid = uuid4()
    with report(path, monkeypatch, rid) as (b, a):
        model = Analyst([FindingsResponse(candidates=proposals(a)[:3])])
        e = extract(b, a, model)
        (task,) = prepare_groups(b, a, e)
        saved = []
        original = b.reconcile
        publish = v3_transactions._publish

        def break_insert(
            conn: sqlite3.Connection, replay: Replay, event: Event, created_at: datetime
        ) -> Receipt:
            if (
                isinstance(event, BudgetFinish)
                and event.outcome
                and isinstance(event.outcome.result, Settlement)
            ):
                # The trigger is created inside the failing transaction and rolls back with it.
                conn.execute("""CREATE TEMP TRIGGER break_insert BEFORE INSERT ON main.v3_quotes
                    BEGIN SELECT RAISE(ABORT, 'test crash'); END""")
            return publish(conn, replay, event, created_at)

        def intercept(f: BudgetFinish) -> None:
            saved.append(f)
            original(f)

        monkeypatch.setattr(b, "reconcile", intercept)
        with monkeypatch.context() as patch:
            patch.setattr(v3_transactions, "_publish", break_insert)
            with pytest.raises(RuntimeError, match="unknown"):
                run_group(b, task, model)
        assert len(saved) == 1
        with closing(sqlite3.connect(path)) as conn:
            assert conn.execute("SELECT count(*) FROM v3_findings").fetchone() == (0,)
        original(saved[0])
        original(saved[0])
        assert run_group(b, task, model) == saved[0].outcome.result
        assert len(model.requests) == 2
        assert len(read_evidence(path, rid, releasing=True).evidence) == 3
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("SELECT count(DISTINCT ledger_id) FROM v3_findings").fetchone() == (3,)
        trigger = conn.execute(
            "SELECT sql FROM sqlite_master WHERE name='v3_quotes_immutable_update'"
        ).fetchone()[0]
        conn.execute("DROP TRIGGER v3_quotes_immutable_update")
        conn.execute(
            "UPDATE v3_quotes SET start_char=start_char+1 WHERE finding_id=?",
            (e.finding_ids[0],),
        )
        conn.execute(trigger)
        conn.commit()
    inspected = read_evidence(path, rid)
    assert tuple(v.item.finding_id for v in inspected.evidence) == e.finding_ids[1:]
    assert inspected.withheld[0].reason == "projection_mismatch"
    with pytest.raises(ValueError, match="inconsistent"):
        read_evidence(path, rid, releasing=True)


def test_quantities_and_occurrences(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import json

    source = "Exact Claim measured −$12–$18 per 100 workers in 2024 and 8 kg"
    html = "".join(
        f"<h2>Results {i}</h2><p>{source} among comparable sites in the same area "
        "during the complete study period with full reporting across all groups. "
        + "The study measured effects at several sites. " * 22
        + "</p>"
        for i in range(12)
    )
    with report(tmp_path / "numeric.db", monkeypatch, uuid4(), html=html) as (_, a):
        items = proposals(a)
        items[0]["supporting"] = items[1]["primary"]
        e = outcome(a, items[:2]).result
        policy = FindingPolicy(a, e)
        data = judgment(e.finding_ids[0])
        data["statement"] = source
        good = Assessment.model_validate_json(json.dumps(data))
        assert isinstance(policy.decide(good), Admission)
        for text, replacement in (
            ("−", "+"),
            ("$", "€"),
            ("18", "19"),
            ("100", "10"),
            ("2024", "2025"),
            ("kg", "mg"),
            ("workers", "people"),
        ):
            bad = good.model_copy(update={"statement": source.replace(text, replacement)})
            assert policy.decide(bad).reason == "numeric_mismatch"
        c = e.candidates[0]
        for quotes in (
            tuple(reversed(c.quotes)),
            (c.quotes[0].model_copy(update={"sentence_id": c.quotes[1].sentence_id}),),
        ):
            corrupted = c.model_copy(update={"quotes": quotes})
            with pytest.raises(ValueError):
                policy.view.verify(corrupted)
        for field, value in (
            ("snapshot_sha256", "a" * 64),
            ("run", a.source.run.model_copy(update={"run_id": uuid4()})),
        ):
            with pytest.raises(ValueError):
                FindingPolicy(
                    a.model_copy(update={"source": a.source.model_copy(update={field: value})}), e
                )
        start = perf_counter()
        for _ in range(100):
            assert isinstance(policy.decide(good), Admission)
        print("100 admission decisions", perf_counter() - start)


def test_retry_intent_interruption(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Interrupt(Responses):
        def generate(self, request: LLMRequest) -> BaseModel:
            if self.requests:
                self.requests.append(request)
                raise KeyboardInterrupt
            return super().generate(request)

    path = tmp_path / "intent.db"
    rid = uuid4()
    with report(path, monkeypatch, rid) as (b, a):
        model = Interrupt([FindingsResponse(candidates=[{}])])
        with pytest.raises(KeyboardInterrupt):
            extract(b, a, model)
    from researchassistant.contracts.v3_common import IncompatibleRun

    with pytest.raises(IncompatibleRun, match="unresolved"), owner(path, run_id=rid):
        pytest.fail("uncertain run resumed")
    assert len(model.requests) == 2
    state = read_checkpoint(path, rid)
    assert len(state.uncertain) == 1 and state.uncertain[0].number == 2


def test_parallel_reservation_and_completion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from threading import Barrier

    with report(tmp_path / "parallel.db", monkeypatch, uuid4()) as (b, a):
        both = Barrier(2)

        class Concurrent(Analyst):
            def generate(self, request: LLMRequest) -> BaseModel:
                if request.stage == LLMStage.ANALYST:
                    both.wait(timeout=10)
                    assert b.scheduler.physical_stages["analyst"] == 2
                    both.wait(timeout=10)
                return super().generate(request)

        model = Concurrent([FindingsResponse(candidates=proposals(a))])
        state = analyze_v3_sources(b, (a,), lambda: model)
        assert len(validated(state).evidence) == 8
        assert not any(b.scheduler.physical_stages.values())
        assert [
            s.quote.work.index for s in state.budget.starts if s.quote.work.stage == "analyst"
        ] == [0, 1]
        assert (
            len(
                [
                    f.usage
                    for f in state.budget.finishes
                    if f.outcome and f.outcome.attempt.group_id and f.usage
                ]
            )
            == 2
        )


def test_mixed_and_lost_qualification(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with report(tmp_path / "mixed.db", monkeypatch, uuid4()) as (b, a):
        items = proposals(a)
        items[0]["contextual"] = items[2]["primary"]
        items[0]["material"] = True
        model = Analyst(
            [
                FindingsResponse(candidates=[None, *items[:2]]),
                FindingsResponse(candidates=[None, *items[:2]]),
            ]
        )
        state = analyze_v3_sources(b, (a,), lambda: model)
        assert len(model.requests) == 3
        result = validated(state)
        assert len(result.evidence) == 1
        assert result.withheld[0].reason == "qualification_required"
        assert state.extractions[0].issues[0].reason == "invalid_child"
        assert result.evidence[0].item.assessment.relationship == "challenges"
        assert result.evidence[0].direction.value == "support"


def test_held_tokens_and_constrained_group(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from researchassistant.agents import v3_analysis
    from researchassistant.contracts.v3_actions import SourceRef
    from researchassistant.providers.v3_admission import RunBudget
    from researchassistant.providers.v3_budget import Work

    template = v3_analysis.analyst_template

    def constrained(budget: RunBudget, source: SourceRef, round_number: int) -> Work:
        return template(budget, source, round_number).model_copy(update={"source_tokens": 39000})

    monkeypatch.setattr(v3_analysis, "analyst_template", constrained)
    with report(tmp_path / "tokens.db", monkeypatch, uuid4()) as (b, a):
        items = proposals(a)
        model = Analyst([FindingsResponse(candidates=items)], missing=True)
        state = analyze_v3_sources(b, (a,), lambda: model)
        result = validated(state)
        assert not result.pending and not state.budget.holds
        assert len(model.requests) < 3
        assert result.withheld and all(w.reason.endswith("/tokens") for w in result.withheld)
        assert len(state.budget.unmeasured) >= 1
        assert state.budget.balance(f"source/{a.source.source_id}/tokens").remaining >= 0


@pytest.mark.slow
def test_cross_omission_and_unmapped_table() -> None:
    from test_v3_handoffs import run, sample
    from test_v3_passages import mapped
    from test_v3_pdf_capture import _capture, _pdf

    from researchassistant.contracts.v3_actions import Assignment, mapped_passages
    from researchassistant.contracts.v3_capture import CapturePolicy, MappedSnapshot
    from researchassistant.contracts.v3_findings import Range
    from researchassistant.contracts.v3_passages import PassageQueries, PassageReceipt, WindowScore
    from researchassistant.contracts.v3_retrieval import RetrievalMode
    from researchassistant.evidence.v3_quotes import Occurrences
    from researchassistant.providers.v3_web import capture_web

    def view(doc: MappedSnapshot) -> Occurrences:
        _, a, _ = sample(run())
        source = a.source.model_copy(
            update=dict(
                run=a.source.run.model_copy(update=dict(run_id=doc.run_id)),
                snapshot_id=doc.snapshot_id,
                snapshot_sha256=doc.snapshot_sha256,
            )
        )
        spans = mapped_passages(doc, subdivide=True)
        window = WindowScore(
            sentence_ids=tuple(s.sentence_id for s in spans),
            keyword=1,
            semantic=None,
            gap=None,
            cues=1,
            section=1,
            score=1,
        )
        receipt = PassageReceipt(
            inputs=PassageQueries(),
            band="normal",
            slots=3,
            status=RetrievalMode(resources="a" * 64, mode="keyword", reason="disabled"),
            windows=(window,),
            omissions=("preview_unknown",),
            request_sha256="b" * 64,
            input_tokens=1000,
            downstream_tokens=1000,
        )
        return Occurrences(
            Assignment(
                source=source,
                round_number=a.round_number,
                direction=a.direction,
                origin_ids=a.origin_ids,
                snapshot=doc,
                selected=spans,
                finding_limit=3,
                retrieval=receipt,
            )
        )

    pdf = view(mapped(_capture(_pdf(190, words=20), pages=12)))
    first, second = next(
        (x, y) for x, y in zip(pdf.all, pdf.all[1:], strict=False) if y.page - x.page > 1
    )
    with pytest.raises(ValueError, match="boundary|omission"):
        pdf.bind("primary", Range(sentence_id=first.sentence_id, end_id=second.sentence_id))
    web = view(
        mapped(
            capture_web(
                b"<table><tr><td>North</td><td>45</td></tr></table>",
                policy=CapturePolicy.for_claim("Exact Claim"),
            )
        )
    )
    cell = next(p for p in web.all if p.text == "45")
    with pytest.raises(ValueError, match="ambiguous|unmapped"):
        web.bind("primary", Range(sentence_id=cell.sentence_id, end_id=cell.sentence_id))


@pytest.mark.parametrize(
    ("statement", "relationship", "expected"),
    [
        ("The study describes projected effects on crop yields.", "qualifies", None),
        ("For a modeled scenario the study projects crop losses.", "qualifies", None),
        (
            "The study establishes crop losses in all settings.",
            "qualifies",
            "qualification_required",
        ),
        (
            "The study reports estimates and does not establish that exposure would cause illness.",
            "supports",
            None,
        ),
        (
            "The study does not establish that exposure causes illness, but exposure causes death.",
            "supports",
            "unsupported_causation",
        ),
    ],
)
def test_projection_qualifications_and_denied_causation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    statement: str,
    relationship: str,
    expected: str | None,
) -> None:
    with report(tmp_path / "projection.db", monkeypatch, uuid4()) as (_, assignment):
        extraction = outcome(assignment, proposals(assignment)[:1]).result
        candidate = extraction.candidates[0]
        data = judgment(extraction.finding_ids[0])
        data.update(verification="v2", statement=statement, relationship=relationship)
        assessment = Assessment.model_validate_json(json.dumps(data))
        assert unsafe(candidate, assessment) == expected
