"""Offline extraction against an actual captured and frozen report."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4, uuid5

import httpx
import pytest
import test_v3_budget as fixture
from pydantic import BaseModel
from test_v3_execution_settings import settings
from test_v3_handoffs import NOW, sample

from researchassistant.agents.v3_capture import capture_source
from researchassistant.agents.v3_extraction import extract, parse_findings
from researchassistant.agents.v3_passages import prepare_source
from researchassistant.common.retrieval import retrieval_settings
from researchassistant.contracts.discovery_v2 import V2PreviewRequest, discovery_id
from researchassistant.contracts.scraping import ScrapeRequest
from researchassistant.contracts.v3_actions import Assignment
from researchassistant.contracts.v3_common import fingerprint
from researchassistant.contracts.v3_evidence import Attempt, Outcome
from researchassistant.contracts.v3_findings import FindingsResponse
from researchassistant.providers.acquisition import WigoloAcquisitionAdapter
from researchassistant.providers.config import CaptureConfig
from researchassistant.providers.llm import LLMRequest
from researchassistant.providers.v3_admission import RunBudget
from researchassistant.providers.v3_budget import Plan
from researchassistant.research.source_preview import build_claim_preview
from researchassistant.storage.v3_transactions import append


@contextmanager
def report(
    path: Path, monkeypatch: pytest.MonkeyPatch, run_id: UUID, *, html: str | None = None
) -> Iterator[tuple[RunBudget, Assignment]]:
    config = settings().model_copy(update={"local_retrieval": retrieval_settings(False)})
    monkeypatch.setattr(fixture, "settings", lambda: config)
    html = html or "".join(
        (
            f"<h2>Results {i}</h2><p>Exact Claim measured a {i}% effect in Zürich across "
            "the participating sites during the complete study period, with researchers observing "
            "comparable groups and carefully recording outcomes for all participants. "
        )
        + ("The sites were similar in both groups at baseline. " * 21)
        + "</p>"
        for i in range(1, 13)
    )
    adapter = WigoloAcquisitionAdapter(
        CaptureConfig(provider_name="fixture"),
        source_client=httpx.Client(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(
                    200, headers={"content-type": "text/html"}, content=html.encode()
                )
            )
        ),
        host_resolver=lambda _: ("93.184.216.34",),
    )
    with fixture.owner(path, run_id=run_id) as b:
        history, template, _ = sample(b.run)
        for event in (*history.gaps, *history.actions):
            append(path, b.run, event, NOW)
        request = ScrapeRequest(url="https://example.org/report", timeout_seconds=10)
        inputs = adapter.capture_input(request, b.run.raw_claim)
        base = fixture.service("capture")
        work = base.model_copy(
            update={
                "owner": history.actions[0].action_id,
                "bound": base.bound.model_copy(update={"request_sha256": fingerprint(inputs)}),
            }
        )
        assert b.choose((Plan(priority="capture", steps=(work,)),), plan_id=uuid4()).hold
        snapshot = capture_source(b, work, adapter, request).capture.snapshot
        source = template.source.model_copy(
            update={
                "snapshot_id": snapshot.snapshot_id,
                "snapshot_sha256": snapshot.snapshot_sha256,
            }
        )
        key = "preview/01"
        preview = build_claim_preview(
            V2PreviewRequest(
                run_id=run_id,
                identity_key=key,
                artifact_id=discovery_id(run_id, "V2PreviewRequest", key),
                exact_claim=b.run.raw_claim,
                direction=template.direction,
                directions=config.directions,
                source_id=source.source_id,
                snapshot_id=source.snapshot_id,
                snapshot_hash=source.snapshot_sha256,
                preview_identity="source-claim-preview-v2",
            ),
            snapshot,
        )
        from researchassistant.agents.v3_analysis import analyst_template

        analyst = analyst_template(b, source, 6)
        a = prepare_source(b, source, template.origin_ids, analyst, preview=preview)
        assert a.retrieval.band == "exceptional"
        yield b, a


def proposals(a: Assignment) -> list[dict[str, Any]]:
    spans = [s for s in a.selected if "Exact Claim measured" in s.text]
    assert spans
    return [
        dict(
            measurement=f"effect {i}",
            period="study period",
            scope="sites",
            kind="observed",
            proposition=f"The measured effect was result {i}.",
            primary=dict(
                sentence_id=spans[i % len(spans)].sentence_id,
                end_id=spans[i % len(spans)].sentence_id,
            ),
            supporting=None,
            contextual=None,
            material=False,
            pointers=[],
        )
        for i in range(8)
    ]


def outcome(a: Assignment, children: list[dict[str, Any]]) -> Outcome:
    attempt = Attempt(
        source=a.source,
        group_id=None,
        input_sha256=fingerprint(a),
        number=1,
        physical_id=uuid5(a.source.source_id, "extract/1"),
    )
    return parse_findings(a, attempt, FindingsResponse(candidates=children))


@pytest.mark.parametrize("count", [0, 3, 5, 8, 9])
def test_count_and_overflow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, count: int) -> None:
    with report(tmp_path / "report.db", monkeypatch, uuid4()) as (_, a):
        items = proposals(a)
        if count == 9:
            items.append({**items[0], "measurement": "another effect"})
        result = outcome(a, items[:count])
        assert result.state == "completed"
        assert len(result.result.candidates) == min(count, 8)
        assert [x.reason for x in result.result.issues] == (["overflow"] if count == 9 else [])


def test_independent_children_and_attribution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with report(tmp_path / "report.db", monkeypatch, uuid4()) as (_, a):
        p = proposals(a)
        bad = {**p[1], "primary": {"sentence_id": 99999, "end_id": 99999}}
        optional = {**p[2], "supporting": {"sentence_id": 99999, "end_id": 99999}}
        material = {**p[3], "material": True, "contextual": {"sentence_id": 99999, "end_id": 99999}}
        pointer = {
            **p[4],
            "pointers": [
                {
                    "sentence_id": p[4]["primary"]["sentence_id"],
                    "literal": "not present",
                    "kind": "title",
                }
            ],
        }
        result = outcome(a, [p[0], p[0], bad, optional, material, pointer])
        assert len(result.result.candidates) == 2
        reasons = {i.reason for i in result.result.issues}
        assert {
            "duplicate",
            "invalid_range",
            "invalid_supporting",
            "invalid_contextual",
            "missing_qualification",
            "unbound_attribution",
        } <= reasons


class Responses:
    def __init__(self, outputs: list[BaseModel], *, missing: bool = False) -> None:
        self.outputs = outputs
        self.requests: list[LLMRequest] = []
        self.missing = missing

    def generate(self, request: LLMRequest) -> BaseModel:
        self.requests.append(request)
        return self.outputs.pop(0)

    def usage_for(self, request: LLMRequest, output: BaseModel, record: object) -> Any:
        return None if self.missing else fixture.usage()


def test_retry_and_replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with report(tmp_path / "retry.db", monkeypatch, uuid4()) as (b, a):
        provider = Responses(
            [FindingsResponse(candidates=[{}]), FindingsResponse(candidates=proposals(a)[:3])]
        )
        result = extract(b, a, provider)
        assert len(result.candidates) == 3
        assert len(provider.requests) == 2
        assert provider.requests[0] == provider.requests[1]
        assert extract(b, a, provider) == result
        assert len(provider.requests) == 2


def test_mixed_retry_keeps_first_valid_sibling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with report(tmp_path / "mixed-retry.db", monkeypatch, uuid4()) as (b, a):
        items = proposals(a)
        provider = Responses(
            [
                FindingsResponse(candidates=[items[0], None]),
                FindingsResponse(
                    candidates=[{**items[0], "proposition": "Changed on retry."}, items[1]]
                ),
            ]
        )
        first = outcome(a, [items[0]]).result
        result = extract(b, a, provider)
        assert result.finding_ids[0] == first.finding_ids[0]
        assert len(provider.requests) == 2
        assert extract(b, a, provider) == result
        assert len(provider.requests) == 2


def test_empty_is_completed_without_retry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with report(tmp_path / "empty.db", monkeypatch, uuid4()) as (b, a):
        provider = Responses([FindingsResponse(candidates=[])])
        result = extract(b, a, provider)
        assert not result.candidates and result.failure is None
        assert len(provider.requests) == 1
        assert extract(b, a, provider) == result


def test_unknown_attempt_is_not_replayed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Interrupted(Responses):
        def generate(self, request: LLMRequest) -> BaseModel:
            self.requests.append(request)
            raise KeyboardInterrupt()

    with report(tmp_path / "unknown.db", monkeypatch, uuid4()) as (b, a):
        provider = Interrupted([])
        with pytest.raises(KeyboardInterrupt):
            extract(b, a, provider)
        with pytest.raises(RuntimeError, match="unknown"):
            extract(b, a, provider)
        assert len(provider.requests) == 1


def test_report_distinct_costs_and_projection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    statements = [
        (
            "Exact Claim annual spending was $120,000 across the participating facilities "
            "during the year, according to the report's recorded operating expenditures and "
            "financial accounts, which were reviewed by independent researchers and compared "
            "against the detailed records of participating facilities."
        ),
        (
            "Exact Claim labor hours totaled 7,000 hours across the participating facilities "
            "during the year, according to the report's recorded operating expenditures and "
            "financial accounts, which were reviewed by independent researchers and compared "
            "against the detailed records of participating facilities."
        ),
        (
            "Exact Claim repair costs were $30,000 across the participating facilities during "
            "the year, according to the report's recorded operating expenditures and "
            "financial accounts, which were reviewed by independent researchers and compared "
            "against the detailed records of participating facilities."
        ),
        (
            "Exact Claim annual spending was $120,000 across the participating facilities "
            "during the year, according to the report's recorded operating expenditures and "
            "financial accounts, which were reviewed by independent researchers and compared "
            "against the detailed records of participating facilities."
        ),
        (
            "Exact Claim projected spending will reach $150,000 across the participating "
            "facilities next year, according to the report's financial estimates and planning "
            "assumptions."
        ),
        (
            "The projection assumes that current operating conditions and staffing levels "
            "remain unchanged throughout the following year and that no major repairs are "
            "needed."
        ),
    ]
    html = "".join(f"<h2>Results {i}</h2><p>{' '.join(statements)}</p>" for i in range(12))
    with report(tmp_path / "costs.db", monkeypatch, uuid4(), html=html) as (_, a):

        def find(text: str) -> int:
            return next(s.sentence_id for s in a.selected if text in s.text)

        def child(text: str, measurement: str, *, kind: str = "observed") -> dict[str, Any]:
            sid = find(text)
            return dict(
                measurement=measurement,
                period="annual",
                scope="facilities",
                kind=kind,
                proposition=f"The report gives {measurement}.",
                primary=dict(sentence_id=sid, end_id=sid),
                supporting=None,
                contextual=None,
                material=False,
                pointers=[],
            )

        spending = child("annual spending was", "annual spending")
        labor = child("labor hours totaled", "labor hours")
        repair = child("repair costs were", "repair costs")
        projection = child("projected spending will", "projected spending", kind="projected")
        caveat = find("projection assumes")
        projection.update(material=True, contextual=dict(sentence_id=caveat, end_id=caveat))
        repeated_id = next(
            s.sentence_id
            for s in a.selected
            if "annual spending was" in s.text
            and s.sentence_id != spending["primary"]["sentence_id"]
        )
        repeated = {**spending, "primary": {"sentence_id": repeated_id, "end_id": repeated_id}}
        spending["pointers"] = [
            {
                "sentence_id": spending["primary"]["sentence_id"],
                "literal": "Exact Claim",
                "kind": "title",
            }
        ]
        result = outcome(a, [spending, labor, repair, repeated, projection])
        assert result.state == "completed"
        assert len(result.result.candidates) == 4
        assert [issue.reason for issue in result.result.issues] == ["duplicate"]
        assert result.result.candidates[0].pointers[0].literal == "Exact Claim"
        assert len(result.result.candidates[0].quotes) == 2
        assert result.result.candidates[-1].material
        assert any(q.role == "contextual" for q in result.result.candidates[-1].quotes)
        repair.update(material=True, contextual=projection["primary"])
        three = outcome(a, [spending, labor, repair, repeated]).result
        assert [c.key.measurement for c in three.candidates] == [
            "annual spending",
            "labor hours",
            "repair costs",
        ]
        assert [q.role for q in three.candidates[0].quotes] == ["primary", "supporting"]
        assert [q.role for q in three.candidates[2].quotes] == ["primary", "contextual"]
        assert three.finding_ids == result.result.finding_ids[:3]
