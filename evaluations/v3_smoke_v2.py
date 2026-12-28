"""Private child entry point for the pinned V2 synthetic smoke run."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from time import perf_counter
from uuid import UUID


def offline(event: str, args: tuple[object, ...]) -> None:
    if event.startswith(("socket.", "subprocess.", "os.exec", "os.spawn", "os.posix_spawn")) or (
        event == "os.system"
    ):
        raise RuntimeError(f"offline smoke forbids {event}")


def run() -> dict:
    import test_query_production as query
    import test_v2_phase12_production as fake
    from v3_smoke_corpus import CLAIM, QUOTE, RECORDS, SOURCE_TEXT

    from researchassistant.contracts.model_contracts import (
        DiscoveryProvider,
        ResearchControls,
    )
    from researchassistant.contracts.scraping import ScrapeRequest, ScrapeResponse
    from researchassistant.contracts.search import SearchRequest, SearchResponse, SearchResult
    from researchassistant.providers.model_choices import DEFAULT_STAGE_MODELS
    from researchassistant.providers.v2_budget import (
        V2RunCeilings,
        read_v2_physical_call_audit,
    )
    from researchassistant.research import v2_orchestrator as pipeline
    from researchassistant.runtime.application_runtime import repository_identity
    from researchassistant.storage.discovery_store import provider_attempt_audit

    root = Path.cwd()
    if not Path(pipeline.__file__).resolve().is_relative_to(root / "backend/src"):
        raise RuntimeError("V2 resolved outside the frozen export")
    if query.CLAIM != CLAIM or fake.QUOTE != QUOTE:
        raise RuntimeError("frozen model fixture does not match shared corpus")

    class Search(fake._Search):
        def search(self, request: SearchRequest) -> SearchResponse:
            self.requests.append(request)
            return SearchResponse(
                results=[
                    SearchResult(
                        original_url=url,
                        title=title,
                        rank=i + 1,
                        snippet="A bounded observational comparison.",
                    )
                    for i, (url, title) in enumerate(RECORDS)
                ],
                provider_name="synthetic-smoke",
                provider_version="v1",
                adapter_version="v1",
            )

    class Scraper(fake._Scraper):
        def scrape(self, request: ScrapeRequest) -> ScrapeResponse:
            if request.url not in {url for url, _ in RECORDS}:
                raise ValueError("unknown synthetic source")
            self.requests.append(request)
            return ScrapeResponse(
                resolved_url=request.url,
                original_url=request.url,
                content_type="text/plain",
                text=f"{SOURCE_TEXT} Capture location: {request.url}.",
                provider_name="synthetic-smoke",
                provider_version="v1",
            )

    model, search, scraper = query._ConceptModel(), Search(), Scraper()
    controls = ResearchControls(
        discovery_providers=(DiscoveryProvider.EXA,),
        sources_per_stance_per_round=20,
        metadata_depth=30,
        seed_expansion_enabled=True,
        scholarly_search_mode="lexical",
    )
    path = root / "smoke.sqlite"
    if path.exists():
        raise FileExistsError(path)
    run_id = UUID(int=101)
    routing = fake._selected_routing(DEFAULT_STAGE_MODELS).model_copy(
        update={"repository_revision": repository_identity(root)}
    )
    start = perf_counter()
    result = pipeline.run_v2_production_pipeline(
        CLAIM,
        db_path=path,
        directions=query.DIRECTIONS,
        discovery_providers=controls.discovery_providers,
        search_providers={DiscoveryProvider.EXA: search},
        wigolo_provider=scraper,
        llm_provider=model,
        routing_config=routing,
        ceilings=V2RunCeilings(),
        run_id=run_id,
        clock=lambda: fake.NOW,
        research_controls=controls,
    )
    elapsed = perf_counter() - start
    audit = read_v2_physical_call_audit(path, run_id)
    discovery = provider_attempt_audit(path, run_id)
    return {
        "settings": {
            "metadata_depth": 30,
            "providers": ["exa"],
            "routing": routing.fingerprint_payload(),
            "ceilings": V2RunCeilings().model_dump(mode="json"),
        },
        "wall_seconds": elapsed,
        "calls": {
            "model": len(model.requests),
            "search": len(search.requests),
            "capture": len(scraper.requests),
            "model_receipt_starts": len(audit.starts),
            "search_receipt_starts": len(discovery.starts),
        },
        "released": result.state == pipeline.V2ProductionState.RELEASED,
        "state": result.state.value,
        "failure_reason": result.failure_reason,
        "sources": [s.model_dump(mode="json") for s in result.final_output.recommended_sources]
        if result.final_output
        else None,
        "synthesis": result.final_output.synthesis.model_dump(mode="json")
        if result.final_output
        else None,
        "budget": result.budget.model_dump(mode="json"),
        "source_count": len(result.final_output.all_surviving_sources)
        if result.final_output
        else None,
    }


if __name__ == "__main__":
    sys.addaudithook(offline)
    sys.path[:0] = [
        str(Path(__file__).parent),
        *(str(Path.cwd() / p) for p in ("backend/src", "tests", ".")),
    ]
    print(json.dumps(run(), default=str))
