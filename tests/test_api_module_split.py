"""Contract parity, request isolation and snapshot ownership across the API move."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest
from api_contract_support import contract_inventory, registered_routes
from fastapi.testclient import TestClient
from pydantic import ValidationError as PydanticValidationError
from review_schema_compatibility import normalize_approved_additive_fields
from test_mlp3_api import FakeController, FakeServices
from test_v2_phase10_reviewer_ledger import Phase10Provider, _approved, _run
from test_v2_phase11_final_output import _continuation, _synthesis

from researchassistant.agents.v2_final_output import build_v2_final_research_output
from researchassistant.api import api
from researchassistant.api.application_services import result_reads
from researchassistant.api.constants import API_VERSION
from researchassistant.api.http_contracts import ResearchStartInput
from researchassistant.contracts.models import ValidationError
from researchassistant.contracts.v3_evidence import Assessment, Axes, Review
from researchassistant.storage.store import ReadOnlyStore, insert_v2_artifact
from researchassistant.storage.v3_rows import V3AuditFinding


def test_firecrawl_start_budget_defaults_to_zero_and_enforces_bounds() -> None:
    assert ResearchStartInput(raw_claim="claim").firecrawl_max_cost_usd == Decimal("0")
    for value in ("0", "0.05", "20"):
        assert ResearchStartInput(
            raw_claim="claim", firecrawl_max_cost_usd=value
        ).firecrawl_max_cost_usd == Decimal(value)
    for value in ("-0.01", "20.01"):
        with pytest.raises(PydanticValidationError):
            ResearchStartInput(raw_claim="claim", firecrawl_max_cost_usd=value)


def test_routes_schemas_and_offline_responses_match_before_split(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    before = json.loads((Path(__file__).parent / "fixtures/api-contract-before.json").read_text())
    after = contract_inventory(monkeypatch, tmp_path)
    # Compare all pre-existing routes and response bytes after excluding the
    # separately tested read-only discovery projections.
    routes = after["routes"]
    assert len(routes) == len({(method, path) for method, path, _, _ in routes}) == 24
    for suffix, name, schemas in (
        ("source-leads", "source_leads", ("SourceLead", "SourceLeadStage", "SourceLeadsPage")),
        ("live-sources", "live_sources", ("LiveSourceCard", "LiveSourcesPage")),
    ):
        path = f"/api/research/{{run_id}}/{suffix}"
        assert [row for row in routes if row[1] == path] == [["GET", path, name, 200]]
        after["routes"] = [row for row in after["routes"] if row[1] != path]
        after["openapi"]["paths"].pop(path)
        for schema in schemas:
            after["openapi"]["components"]["schemas"].pop(schema)
    # R21 documents the existing catalog wire projection without changing any
    # response bytes. Compare the rest of the original inventory unchanged.
    for name in ("ModelOptionDisplay", "ModelOptionsResponse"):
        assert name in after["openapi"]["components"]["schemas"]
        after["openapi"]["components"]["schemas"].pop(name)
    catalog = after["openapi"]["paths"]["/api/model-options"]["get"]["responses"]["200"]
    assert catalog["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ModelOptionsResponse"
    }
    catalog["content"]["application/json"]["schema"] = before["openapi"]["paths"][
        "/api/model-options"
    ]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    # R27 corrects only the previously documented 422 validation envelopes.
    schemas = after["openapi"]["components"]["schemas"]
    assert schemas.pop("RequestErrorResponse") == {
        "additionalProperties": False,
        "properties": {"detail": {"title": "Detail", "type": "string"}},
        "required": ["detail"],
        "title": "RequestErrorResponse",
        "description": "Redacted HTTP input error; never includes submitted fields or values.",
        "type": "object",
    }
    assert "HTTPValidationError" not in schemas
    for path, methods in before["openapi"]["paths"].items():
        for method, operation in methods.items():
            previous = operation["responses"].get("422")
            current = after["openapi"]["paths"][path][method]["responses"]
            if previous is not None:
                assert current["422"] == {
                    "description": "Validation Error",
                    "content": {
                        "application/json": {
                            "schema": {"$ref": "#/components/schemas/RequestErrorResponse"}
                        }
                    },
                }
                current["422"] = previous
    # Removing the default HTTP schema also removes its short-name collision
    # with the real research ValidationError definition.
    research_error = ValidationError.model_json_schema(
        mode="serialization", ref_template="#/components/schemas/{model}"
    )
    research_error.pop("$defs")
    assert schemas["ValidationError"] == research_error
    for name in ("HTTPValidationError", "ValidationError"):
        schemas[name] = before["openapi"]["components"]["schemas"][name]
    # Current product defaults and the 30-source option are intentional changes
    # to the API surface; compare the remaining pre-split bytes to the fixture.
    for schema_name, source_field, depth_field, old_source in (
        ("InterfaceSettings", "sourceTarget", "metadataDepth", 10),
        ("ResearchStartInput", "sources_per_stance_per_round", "metadata_depth", 10),
    ):
        properties = schemas[schema_name]["properties"]
        assert properties[source_field]["default"] == old_source
        assert properties[source_field]["enum"][-1] == 30
        assert properties[depth_field]["default"] == 30
        assert properties[depth_field]["enum"] == [10, 20, 30, 50]
        properties[depth_field]["enum"].remove(30)
        properties[source_field]["default"] = old_source
        properties[source_field]["enum"].pop()
        properties[depth_field]["default"] = 20
    for schema_name, token_field in (
        ("InterfaceSettings", "maxTokens"),
        ("ResearchStartInput", "max_tokens"),
    ):
        token_limit = schemas[schema_name]["properties"][token_field]
        expected = 5_000_000 if schema_name == "ResearchStartInput" else 1_000_000
        assert token_limit["default"] == token_limit["maximum"] == expected
        token_limit.update(default=500_000, maximum=500_000)
    product = schemas["V2ProductDiscoveryPolicy"]["properties"]
    assert product["max_acquisition_per_round"]["default"] == 60
    assert product["max_acquisition_per_round"]["maximum"] == 60
    assert product["sources_per_direction_per_round"]["enum"][-1] == 30
    product["max_acquisition_per_round"].update(default=25, maximum=25)
    product["sources_per_direction_per_round"]["enum"].pop()
    for response in after["responses"]:
        if response["path"] == "/api/preferences" and response["status"] == 200:
            assert response["body"].pop("providerRequestLimits") == {}
            assert response["body"]["sourceTarget"] == 10
            assert response["body"]["metadataDepth"] == 30
            assert response["body"]["maxTokens"] == 1_000_000
            response["body"].update(sourceTarget=10, metadataDepth=20, maxTokens=500_000)
    normalize_approved_additive_fields(
        after["openapi"]["components"]["schemas"], reference_root="components/schemas"
    )
    # The V3 audit row brings its own assessment schemas into OpenAPI. Verify
    # each complete component before excluding the V3 projection from the older
    # pre-split inventory. FastAPI omits explicit null defaults in OpenAPI.
    for model in (V3AuditFinding, Assessment, Axes, Review):
        expected_schema = model.model_json_schema(
            mode="serialization", ref_template="#/components/schemas/{model}"
        )
        expected_schema.pop("$defs", None)
        if model is Assessment:
            for field in ("review", "verification"):
                assert expected_schema["properties"][field].pop("default") is None
        assert schemas.pop(model.__name__) == expected_schema
    # V3 adds a separate read-only projection while legacy responses stay unchanged.
    v3_field = schemas["LiveRunSnapshot"]["properties"].pop("v3_metrics")
    assert v3_field == {"anyOf": [{"$ref": "#/components/schemas/V3Metrics"}, {"type": "null"}]}
    assert schemas["LiveRunSnapshot"]["properties"].pop("v3_resume_settings") == {
        "anyOf": [{"$ref": "#/components/schemas/V3ResumeSettings"}, {"type": "null"}]
    }
    for field, default in (
        ("v3_waiting_for_capacity", None),
        ("v3_review_status", None),
        ("v3_review_issues", []),
    ):
        value = schemas["LiveRunSnapshot"]["properties"].pop(field)
        assert value.get("default", None) == default
    round_field = schemas["LiveRunSnapshot"]["properties"]["current_research_round"]
    assert round_field["maximum"] == 6
    round_field["maximum"] = 4
    for name in (
        "Gap",
        "Stopping",
        "V3Balance",
        "V3BudgetProgress",
        "V3Finding",
        "V3Metrics",
        "V3Timeline",
        "V3RoundActivity",
        "V3Activity",
        "V3Original",
        "V3Page",
        "V3Quote",
        "V3Rank",
        "V3Row",
        "V3RunRef",
        "V3ResumeSettings",
        "V3StageModelSelections",
        "ModelAlias",
        "CitationProvider",
        "GapJudgment",
        "GapAssessment",
        "EvidenceStatus",
        "V3AcquisitionRouteMetrics",
        "V3DiscoveryProviderMetrics",
    ):
        schemas.pop(name, None)
    # The result display and live progress expose optional presentation metadata.
    optional_string = [{"type": "string"}, {"type": "null"}]
    for model, field, title in (
        ("LiveRunSnapshot", "cost_budget_limit_usd", "Cost Budget Limit Usd"),
        ("V2EvidenceDisplayItem", "publication_date", "Publication Date"),
        ("V2EvidenceDisplayItem", "doi", "Doi"),
        ("V2EvidenceDisplayItem", "publication_venue", "Publication Venue"),
    ):
        assert schemas[model]["properties"].pop(field) == {
            "anyOf": optional_string,
            "title": title,
        }
    assert schemas["V2EvidenceDisplayItem"]["properties"].pop("authors") == {
        "default": [],
        "items": {"type": "string"},
        "title": "Authors",
        "type": "array",
    }
    snapshots = [
        response
        for response in after["responses"]
        if response["path"] == "/api/research/00000000-0000-0000-0000-000000000001"
        and response["status"] == 200
    ]
    assert len(snapshots) == 1
    assert snapshots[0]["body"].pop("cost_budget_limit_usd") is None
    # New optional providers and the retired checkbox extend the product contract.
    for path, method in (("/api/credentials", "post"), ("/api/configuration", "get")):
        parameters = after["openapi"]["paths"][path][method]["parameters"]
        assert [item["name"] for item in parameters[-3:]] == [
            "use_brave",
            "use_serper",
            "use_serper_scholar",
        ]
        assert all(item["schema"]["default"] is False for item in parameters[-3:])
        del parameters[-3:]
    for provider in ("brave", "serper", "serper_scholar"):
        for model, field in (
            ("InterfaceSettings", "use" + "".join(part.title() for part in provider.split("_"))),
            ("ConfigurationCheckInput", f"use_{provider}"),
            ("ResearchStartInput", f"use_{provider}"),
        ):
            assert schemas[model]["properties"].pop(field)["default"] is False
        if provider != "serper_scholar":  # Scholar uses the existing Serper credential.
            key = schemas["CredentialSetupRequest"]["properties"].pop(f"{provider}_api_key")
            assert {"type": "null"} in key["anyOf"]
    start = schemas["ResearchStartInput"]
    # The shared start envelope now accepts V3 selections and retrieval options.
    assert start["properties"].pop("semantic_retrieval")["default"] is True
    assert start["properties"].pop("citation_providers")["default"] == []
    firecrawl = start["properties"].pop("firecrawl_max_cost_usd")
    assert firecrawl["default"] == "0"
    assert firecrawl["anyOf"][0] == {"maximum": 20.0, "minimum": 0.0, "type": "number"}
    assert firecrawl["anyOf"][1]["type"] == "string"
    assert start["properties"]["stage_models"]["anyOf"] == [
        {"$ref": "#/components/schemas/V3StageModelSelections"},
        {"$ref": "#/components/schemas/StageModelSelections"},
    ]
    assert start["properties"]["use_crossref"]["default"] is False
    previous_start = before["openapi"]["components"]["schemas"]["ResearchStartInput"]
    start["properties"]["stage_models"] = previous_start["properties"]["stage_models"]
    start["properties"]["use_crossref"] = previous_start["properties"]["use_crossref"]
    assert "acknowledged_public" not in start["required"]
    assert start["properties"]["acknowledged_public"]["anyOf"] == [
        {"type": "boolean"},
        {"type": "null"},
    ]
    previous = before["openapi"]["components"]["schemas"]["ResearchStartInput"]
    start["required"] = previous["required"]
    start["properties"]["acknowledged_public"] = previous["properties"]["acknowledged_public"]
    for response in after["responses"]:
        if response["path"] == "/api/preferences" and response["status"] == 200:
            assert response["body"].pop("useBrave") is False
            assert response["body"].pop("useSerper") is False
            assert response["body"].pop("useSerperScholar") is False
        # macOS resolves /fixture through the /private symlink.
        if response["status"] == 404 and isinstance(response["body"].get("detail"), dict):
            detail = response["body"]["detail"]
            if detail.get("message", "").endswith("/private/fixture/absent.sqlite3"):
                detail["message"] = detail["message"].replace("/private/fixture/", "/fixture/")
    # The redesigned result page reads display-only source labels and can request
    # a read-only, revalidated export of a released brief.
    title_display = schemas["V2SourceTitleDisplay"]["properties"]
    for field in (
        "heading",
        "source_name",
        "source_kind",
        "study_design",
        "publisher_interest",
        "year",
        "lead_author",
    ):
        assert title_display.pop(field) == {
            "anyOf": optional_string,
            "title": field.replace("_", " ").title(),
        }
    assert schemas.pop("BriefExportFormat") == {
        "enum": ["markdown", "pdf", "docx"],
        "title": "BriefExportFormat",
        "type": "string",
    }
    export_operation = after["openapi"]["paths"].pop("/api/research/{run_id}/export")
    assert list(export_operation) == ["get"]
    assert set(export_operation["get"]["responses"]["200"]["content"]) == {
        "text/markdown; charset=utf-8",
        "application/pdf",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    }
    after["routes"].remove(["GET", "/api/research/{run_id}/export", "export_brief", 200])
    # The health version intentionally rejects stale local backends.
    assert after["openapi"]["info"]["version"] == API_VERSION
    after["openapi"]["info"]["version"] = before["openapi"]["info"]["version"]
    version = after["openapi"]["components"]["schemas"]["ApiHealth"]["properties"]["api_version"]
    assert version["default"] == API_VERSION
    version["default"] = before["openapi"]["components"]["schemas"]["ApiHealth"]["properties"][
        "api_version"
    ]["default"]
    for response, previous in zip(after["responses"], before["responses"], strict=True):
        if response["path"] == "/api/health" and response["status"] == 200:
            assert response["body"]["api_version"] == API_VERSION
            response["body"]["api_version"] = previous["body"]["api_version"]

    def differences(left: object, right: object, path: str = "") -> list[str]:
        if isinstance(left, dict) and isinstance(right, dict):
            return [
                entry
                for key in left.keys() | right.keys()
                for entry in differences(left.get(key), right.get(key), f"{path}/{key}")
            ]
        if isinstance(left, list) and isinstance(right, list) and len(left) == len(right):
            return [
                entry
                for index, (a, b) in enumerate(zip(left, right, strict=True))
                for entry in differences(a, b, f"{path}/{index}")
            ]
        return [] if left == right else [f"{path}: {str(left)[:150]} != {str(right)[:150]}"]

    assert after == before, "\n".join(differences(after, before))


def test_every_route_shares_session_host_and_origin_guard() -> None:
    runtime = api.ApiRuntime(controller=FakeController({}), services=FakeServices(), environment={})
    app = api.create_app(
        runtime, load_keychain_on_start=False, allowed_hosts=("testserver",), session_token="a" * 64
    )
    client = TestClient(app)
    for route in registered_routes(app.routes):
        path = route.path.replace("{run_id}", str(UUID(int=1))).replace("{name}", "mimo")
        for method in route.methods:
            response = client.request(method, path)
            assert response.status_code == 401, (method, path)
            assert response.json() == {"detail": "Desktop session required."}
            for headers in (
                {"Origin": "https://outside.example"},
                {"Host": "outside.example"},
            ):
                response = client.request(
                    method, path, headers={"Authorization": "Bearer " + "a" * 64, **headers}
                )
                assert response.status_code == 403, (method, path)


def test_import_facades_create_no_runtime_or_application() -> None:
    script = """
import importlib
from researchassistant.api.live_service import LiveResearchController
from researchassistant.api.service_manager import WigoloServiceManager
def fail(*args: object, **kwargs: object) -> None:
    raise AssertionError("import constructed a global runtime")
LiveResearchController.__init__ = fail
WigoloServiceManager.__init__ = fail
canonical = importlib.import_module("researchassistant.api.api")
compatibility = importlib.import_module("frontend.api")
assert canonical is compatibility
assert "app" not in canonical.__dict__
assert "runtime" not in canonical.__dict__
assert canonical._default_application.cache_info().currsize == 0
"""
    subprocess.run([sys.executable, "-c", script], check=True, capture_output=True, text=True)


def test_legacy_lazy_app_and_runtime_are_one_explicitly_requested_pair(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[api.ApiRuntime] = []

    def factory() -> api.ApiRuntime:
        runtime = api.ApiRuntime(
            controller=FakeController({}), services=FakeServices(), environment={}
        )
        calls.append(runtime)
        return runtime

    monkeypatch.setattr(api, "create_default_runtime", factory)
    api._default_application.cache_clear()
    try:
        first = api.app
        assert api.app is first
        assert api.runtime is calls[0]
        assert len(calls) == 1
        # The V3 settings router replaces the two legacy profile/configuration GETs.
        assert len(list(registered_routes(first.routes))) == 22
    finally:
        api._default_application.cache_clear()


@pytest.mark.parametrize("endpoint", ("v2-result", "v2-evidence"))
@pytest.mark.parametrize(
    "artifact_key",
    (
        api.V2_FINAL_OUTPUT_ARTIFACT_KEY,
        api.V2_FINAL_OUTPUT_PHASE13_ARTIFACT_KEY,
        api.V2_FINAL_OUTPUT_LEGACY_ARTIFACT_KEY,
    ),
)
def test_result_requests_use_one_validated_snapshot_and_close_before_projection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, endpoint: str, artifact_key: str
) -> None:
    database, admitted = _run(tmp_path, Phase10Provider([_approved()]))
    output = build_v2_final_research_output(
        reviewer_result=admitted,
        continuation=_continuation(admitted.run_id),
        synthesis=_synthesis(admitted),
        created_at=admitted.completed_at,
    )
    insert_v2_artifact(database, artifact_key, output, admitted.completed_at)
    expected = (
        output.model_dump(mode="json")
        if endpoint == "v2-result"
        else api._build_v2_evidence_display(output, admitted).model_dump(mode="json")
    )
    if endpoint == "v2-evidence":
        # The read service now adds recorded usage and the shared export text to
        # the unchanged evidence projection. Verify those additions separately.
        expected = result_reads.read_evidence(database, admitted.run_id).model_dump(mode="json")
        assert expected["reading_aid_markdown"]
        assert "not recorded" in " ".join(expected["budget_context"])
    before = Path(database).read_bytes()
    open_reader = result_reads.open_read_only_store
    read_artifact = result_reads.read_v2_artifact
    project = result_reads._build_v2_evidence_display
    readers: list[ReadOnlyStore] = []
    connections: list[sqlite3.Connection] = []
    closed: list[bool] = []

    @contextmanager
    def tracked_reader(path: str | Path) -> Iterator[ReadOnlyStore]:
        with open_reader(path) as reader:
            readers.append(reader)
            assert reader.connection.in_transaction
            yield reader
        # Check closure on the request thread that owns this connection.
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            reader.connection.execute("SELECT 1")
        closed.append(True)

    def tracked_artifact(connection: sqlite3.Connection, run_id: UUID, key: str) -> object:
        assert connection.in_transaction
        connections.append(connection)
        return read_artifact(connection, run_id, key)

    def closed_projection(*args: object, **kwargs: object) -> api.V2EvidenceDisplay:
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            readers[0].connection.execute("SELECT 1")
        return project(*args, **kwargs)

    monkeypatch.setattr(result_reads, "open_read_only_store", tracked_reader)
    monkeypatch.setattr(result_reads, "read_v2_artifact", tracked_artifact)
    monkeypatch.setattr(result_reads, "_build_v2_evidence_display", closed_projection)
    runtime = api.ApiRuntime(controller=FakeController({}), services=FakeServices(), environment={})
    client = TestClient(
        api.create_app(runtime, load_keychain_on_start=False, allowed_hosts=("testserver",))
    )
    response = client.get(
        f"/api/research/{admitted.run_id}/{endpoint}", params={"db_path": database}
    )
    assert response.status_code == 200, response.text
    assert response.json() == expected
    assert len(readers) == 1
    assert connections and all(connection is readers[0].connection for connection in connections)
    assert Path(database).read_bytes() == before
    assert closed == [True]
