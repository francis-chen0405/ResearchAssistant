"""Child process for the synthetic release. Run only against an isolated V2 export."""

from __future__ import annotations

import json
import sys
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from uuid import UUID


def offline(event: str, args: tuple[object, ...]) -> None:
    if event.startswith(("socket.", "subprocess.", "os.exec", "os.spawn", "os.posix_spawn")) or (
        event == "os.system"
    ):
        raise RuntimeError(f"forbidden in V2 fixture: {event}")


def exercise() -> dict[str, object]:
    import test_query_production as query
    import test_v2_phase12_production as fake

    from researchassistant.agents.evidence_checkpoint import EARLY_SOURCE_LIMIT
    from researchassistant.contracts import research_policy
    from researchassistant.contracts.artifact_keys import discovery_round_keys
    from researchassistant.contracts.model_contracts import DiscoveryProvider, ResearchControls
    from researchassistant.contracts.research_acquisition import V2AcquisitionProbeOutput
    from researchassistant.platform_support.desktop_settings import InterfaceSettings
    from researchassistant.providers import v2_budget
    from researchassistant.providers.config import DeadlineConfig
    from researchassistant.providers.model_choices import DEFAULT_STAGE_MODELS
    from researchassistant.providers.model_profiles import STANDARD_PROFILE
    from researchassistant.providers.run_scheduler import POLICY
    from researchassistant.research import v2_orchestrator as run
    from researchassistant.research.query_execution import query_provider_budgets
    from researchassistant.runtime.application_runtime import repository_identity
    from researchassistant.storage import store, store_schema

    root = Path.cwd()
    if not Path(run.__file__).resolve().is_relative_to(root / "backend/src"):
        raise RuntimeError("fixture resolved outside V2 export")
    path = root / "fixture.sqlite"
    if path.exists():
        raise FileExistsError(path)
    run_id = UUID(int=101)
    model, search, scraper = query._ConceptModel(), fake._Search(), fake._Scraper()
    controls = ResearchControls(
        discovery_providers=(DiscoveryProvider.EXA,),
        sources_per_stance_per_round=20,
        metadata_depth=50,
        seed_expansion_enabled=True,
        scholarly_search_mode="lexical",
    )
    identity = repository_identity(root)
    routing = fake._selected_routing(DEFAULT_STAGE_MODELS).model_copy(
        update={"repository_revision": identity}
    )
    ceilings = v2_budget.V2RunCeilings()
    start = perf_counter()
    result = run.run_v2_production_pipeline(
        query.CLAIM,
        db_path=path,
        directions=query.DIRECTIONS,
        discovery_providers=controls.discovery_providers,
        search_providers={DiscoveryProvider.EXA: search},
        wigolo_provider=scraper,
        llm_provider=model,
        routing_config=routing,
        ceilings=ceilings,
        run_id=run_id,
        clock=lambda: fake.NOW,
        research_controls=controls,
    )
    seconds = perf_counter() - start
    final = result.final_output
    if (
        result.state != run.V2ProductionState.RELEASED
        or not final
        or not final.release_validation.valid
    ):
        raise ValueError("offline V2 fixture did not release")
    audit = v2_budget.read_v2_physical_call_audit(path, run_id)
    discovery = query.provider_attempt_audit(path, run_id)
    binding = query.read_discovery_binding(path, run_id)
    if (
        len(audit.starts) != len(model.requests)
        or len(discovery.starts) != len(search.requests)
        or None in (*audit.completions, *discovery.completions)
    ):
        raise ValueError("missing synthetic attempt receipt")
    admission = query.V2EvidenceAdmissionBatchResult.model_validate_json(
        store.read_v2_artifact(path, run_id, query.V2_EVIDENCE_ADMISSION_ARTIFACT_KEY).payload_json
    )
    queue = admission.analyst_result.input.queue_result
    acquisition = V2AcquisitionProbeOutput.model_validate_json(
        store.read_v2_artifact(path, run_id, discovery_round_keys(1)[1]).payload_json
    )
    snapshots = {a.snapshot.snapshot_id: a.snapshot for a in acquisition.acquisitions}
    quotes = []
    for source in admission.source_results:
        evidence = source.evidence_record
        if evidence is None:
            raise ValueError("missing admission")
        snapshot = snapshots[evidence.snapshot_id]
        for span in evidence.segment_offsets:
            text = snapshot.normalized_text[span.start_char : span.end_char]
            if (
                text != fake.QUOTE
                or snapshot.run_id != run_id
                or sha256(snapshot.normalized_text.encode()).hexdigest() != evidence.snapshot_sha256
            ):
                raise ValueError("unowned quotation or offset drift")
            quotes.append(
                {
                    "ledger_id": str(evidence.ledger_claim_id),
                    "snapshot_sha256": evidence.snapshot_sha256,
                    "quote": text,
                    **span.model_dump(mode="json"),
                }
            )
    settings = InterfaceSettings()
    budgets = query_provider_budgets(
        tuple(DiscoveryProvider),
        {p: search for p in DiscoveryProvider},
        None,
        discovery_policy=binding.policy,
    )
    standard = (DiscoveryProvider.SERPSEARCH, DiscoveryProvider.EXA, DiscoveryProvider.OPENALEX)
    standard_budgets = query_provider_budgets(
        standard,
        {p: search for p in standard},
        None,
        discovery_policy=binding.policy.model_copy(
            update={
                "metadata_depth": settings.metadataDepth,
                "sources_per_direction_per_round": settings.sourceTarget,
            }
        ),
    )
    fingerprint = routing.fingerprint_payload()
    # TLS policy can differ on a replay host. Report it outside the frozen outcome.
    fingerprint.pop("repository_revision")
    configuration = {
        "claim": query.CLAIM,
        "directions": query.DIRECTIONS.model_dump(mode="json"),
        "run_id": str(run_id),
        "clock": fake.NOW.isoformat(),
        "controls": controls.model_dump(mode="json"),
        "ceilings": ceilings.model_dump(mode="json"),
        "desktop_defaults": settings.model_dump(mode="json", exclude={"dbPath"}),
        "historical_profile": STANDARD_PROFILE.model_dump(mode="json"),
        "active_routes": routing.preflight().model_dump(mode="json")["routing"],
        "routing": fingerprint,
        "deadlines": DeadlineConfig().model_dump(mode="json"),
        "scheduler": asdict(POLICY),
        "discovery": binding.model_dump(
            mode="json",
            include={
                "compiler_identity",
                "ranking_identity",
                "preview_identity",
                "seed_identity",
                "prompt_schema_hash",
                "policy",
                "provider_budgets",
                "provider_configuration_hash",
            },
        ),
        "standard_provider_caps": [b.model_dump(mode="json") for b in standard_budgets],
        "available_provider_caps_at_depth_50": [b.model_dump(mode="json") for b in budgets],
        "semantic_policy": run._semantic_policy_payload(),
        "probe": acquisition.policy_identity,
        "early_sources": EARLY_SOURCE_LIMIT,
        "survivors": research_policy.V2_FOUR_ROUND_SURVIVOR_LIMIT,
        "policies": {k: v for k, v in vars(research_policy).items() if k.endswith("_IDENTITY")},
        "production": {
            k: v
            for k, v in vars(run).items()
            if k.startswith("V2_PRODUCTION_") and isinstance(v, str)
        },
        "physical_prefixes": [
            v2_budget.V2_PHYSICAL_CALL_ARTIFACT_PREFIX,
            v2_budget.V2_PHYSICAL_CALL_LEGACY_ARTIFACT_PREFIX,
        ],
        "round_keys": [discovery_round_keys(i) for i in range(1, 5)],
        "schemas": {
            "writable": store_schema.CURRENT_SCHEMA_VERSION,
            "read_only_min": store_schema.MVP69_SCHEMA_VERSION,
        },
    }
    observation = {
        "origin": "synthetic",
        "raw_http_receipts": None,
        "human_judgments": None,
        "source_order": [str(s.source_id) for s in final.all_surviving_sources],
        "finding_order": [
            str(i.ledger_claim_id) for s in final.synthesis.sections for i in s.items
        ],
        "selection": queue.selection_skip_reason,
        "quotes": quotes,
        "release_sha256": final.release_validation.rendered_output_hash,
        "model_audit": audit.model_dump(mode="json"),
        "simulated_budget": result.budget.model_dump(mode="json"),
        "discovery_attempts": [
            {
                "query": req.query_text,
                "limit": req.limit,
                "reserved_usd": str(intent.reserved_cost_usd),
                "response_hash": receipt.response_hash,
                "status": receipt.status,
                "actual_cost_usd": receipt.actual_cost_usd,
            }
            for req, intent, receipt in zip(
                search.requests, discovery.starts, discovery.completions, strict=True
            )
        ],
        "captures": [req.model_dump(mode="json") for req in scraper.requests],
    }
    return {
        "configuration": configuration,
        "observation": observation,
        "runtime_identity": identity,
        "fixture_seconds": seconds,
    }


if __name__ == "__main__":
    sys.addaudithook(offline)
    sys.path[:0] = [str(Path.cwd() / p) for p in ("backend/src", "tests", ".")]
    print(json.dumps(exercise(), sort_keys=True, allow_nan=False))
