"""Offline V3 CLI process using the real adapters with deterministic HTTP transports."""

from __future__ import annotations

import json
import os
import socket
import time
from pathlib import Path
from uuid import UUID

import httpx
from test_v3_coordinator import concepts
from test_v3_grouped import judgment

from researchassistant.contracts.v3_synthesis import Draft, Interpretation, Statement
from researchassistant.providers.clients import ProviderClients
from researchassistant.providers.v2_factory import (
    V2ProductionFactoryConfig,
    V2ProductionProviderBundle,
    build_v2_production_bundle,
)
from researchassistant.research.v3_coordinator import RoundCoordinator
from researchassistant.runtime import cli
from researchassistant.storage.store import read_cancellation_request

scenario = os.environ["V3_CLI_SCENARIO"]


def no_network(*args: object, **kwargs: object) -> None:
    raise AssertionError("external network must not be used")


socket.socket.connect = no_network


def interrupt(*args: object, **kwargs: object) -> None:
    raise SystemExit(11)


if scenario == "interrupt":
    RoundCoordinator.drive = interrupt


def model(request: httpx.Request) -> httpx.Response:
    payload = json.loads(request.content)
    message = payload["messages"][0]["content"]
    kind = message.split("Requested Pydantic artifact: ", 1)[1].splitlines()[0]
    data = json.loads(
        message.split("<APPLICATION_CONTROLLED_STAGE_INPUT>\n", 1)[1].split(
            "\n</APPLICATION_CONTROLLED_STAGE_INPUT>", 1
        )[0]
    )
    if scenario == "cancel" and kind == "V2InitialPlannerConceptsOutput":
        Path(os.environ["V3_CLI_MARKER"]).write_text("active", encoding="utf-8")
        deadline = time.monotonic() + 50
        while True:
            try:
                read_cancellation_request(
                    os.environ["V3_CLI_DB"], UUID(os.environ["V3_CLI_RUN_ID"])
                )
                break
            except KeyError:
                if time.monotonic() >= deadline:
                    raise RuntimeError("cancellation request did not arrive") from None
                time.sleep(0.05)
    if scenario == "failed":
        return httpx.Response(503, json={"error": "offline provider unavailable"})
    if kind == "V2InitialPlannerConceptsOutput":
        answer = {
            "scope_interpretations": [
                {
                    "description": "Direct evidence for the exact claim",
                    "impact": "An adjacent topic alone is insufficient",
                }
            ],
            "queries": [
                concepts(lane["strategy"].replace("_", " ")).model_dump(mode="json")
                for lane in data["search_lanes"]
            ],
        }
    elif kind in {"ScoutBatch", "V3ScoutBatch"}:
        answer = {
            "run_id": data["run_id"],
            "items": [
                {
                    "item_id": item["item_id"],
                    "decision": "retrieve",
                    "rationale": "Relevant fixture",
                }
                | (
                    {"estimate": "unclear", "reference_field": None, "reference_text": None}
                    if kind == "V3ScoutBatch"
                    else {}
                )
                for item in data["candidates"]
            ],
        }
    elif kind == "FindingsResponse":
        answer = {
            "candidates": [
                {
                    "measurement": "effect",
                    "period": "study period",
                    "scope": "sites",
                    "kind": "observed",
                    "proposition": "The study measured an effect across sites.",
                    "primary": {"sentence_id": 2, "end_id": 2},
                    "supporting": None,
                    "contextual": None,
                    "material": False,
                    "pointers": [],
                }
            ]
        }
    elif kind == "AnalysisResponse":
        answer = {
            "assessments": [
                judgment(fid) | {"relationship": "supports"} for fid, _ in data["findings"]
            ]
        }
    elif kind == "DirectorDecision":
        answer = {
            "sufficient": False,
            "priorities": [],
            "strategy": "No further funded work",
            "intent": "stop",
            "stop_reason": "Fixture limit",
            "override_id": None,
            "justification": None,
            "extension": None,
        }
    elif kind == "Draft":
        findings = data["findings"] if "findings" in data else data["evidence"]["findings"]
        evidence = data if "findings" in data else data["evidence"]
        answer = Draft(
            statements=tuple(
                Statement(
                    finding_id=f["finding_id"],
                    ledger_id=UUID(f["ledger_id"]),
                    source_id=UUID(f["source_id"]),
                    passage_indexes=(0,),
                    relationship=f["relationship"],
                    text=f["passages"][0]["text"][:1000],
                    qualifiers=tuple(f["qualifiers"]),
                )
                for f in findings
            ),
            gap_ids=tuple(evidence["evidence_status"]["unresolved_gap_ids"]),
            interpretation=Interpretation(
                finding_ids=tuple(f["finding_id"] for f in findings),
                text="The findings describe the measured effect within the study scope.",
            )
            if evidence["evidence_status"]["status"] != "insufficient"
            else None,
        ).model_dump(mode="json")
    elif kind == "ReviewResponse":
        answer = dict(
            draft_sha256=data["draft_sha256"],
            statements=[
                dict(statement_id=sid, failed=[], reason="Checked against the passages")
                for sid in data["statement_ids"]
            ],
            global_failures=[],
            reason="Checked the complete draft",
        )
    else:
        raise AssertionError(kind)
    return httpx.Response(
        200,
        json={
            "model": payload["model"],
            "service_tier": "default",
            "choices": [{"message": {"content": json.dumps(answer)}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 100, "total_tokens": 200},
        },
    )


def search(request: httpx.Request) -> httpx.Response:
    results = (
        []
        if scenario == "blocked"
        else [{"url": "https://example.org/report", "title": "Exact Claim study"}]
    )
    return httpx.Response(200, json={"costDollars": {"total": 0.007}, "results": results})


def source(request: httpx.Request) -> httpx.Response:
    html = (
        "<h2>Results</h2><p>Exact Claim measured a 5% effect in Zürich across the "
        "participating sites during the complete study period, with researchers observing "
        "comparable groups and carefully recording outcomes for all participants. "
        + "The groups were similar at baseline. " * 50
        + "</p>"
    )
    return httpx.Response(200, headers={"content-type": "text/html"}, text=html)


with (
    httpx.Client(base_url="https://api.openai.com/v1", transport=httpx.MockTransport(model)) as llm,
    httpx.Client(base_url="https://api.exa.ai", transport=httpx.MockTransport(search)) as page,
    httpx.Client(transport=httpx.MockTransport(source)) as capture,
):
    clients = ProviderClients(
        llm=llm, search=page, source=capture, host_resolver=lambda _: ("93.184.216.34",)
    )

    def bundle(config: V2ProductionFactoryConfig) -> V2ProductionProviderBundle:
        return build_v2_production_bundle(config, clients=clients)

    cli.build_v2_production_bundle = bundle
    raise SystemExit(cli.main(identity_provider=lambda: "fixture"))
