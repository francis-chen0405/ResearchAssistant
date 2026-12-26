# Architecture

ResearchAssistant is a local desktop application for research on a precise claim. The Electron shell serves a static Next.js renderer and starts a bundled Python backend on loopback. Research execution, provider credentials, SQLite access, and acquisition stay in the backend. The renderer has no direct filesystem, database, process, or provider access. There is no hosted application backend.

Fresh desktop/API and CLI starts use the shared V3 production runner.
The database worker lock covers identity selection and execution. A saved
V2 identity selects the historical runner. V3 freezes controls, model routes,
budgets and acquisition policy and checks them again on resume. Inspection
and export use the saved journal independently of execution eligibility.

Initial queries rotate across providers and directions. The page worker
persists normalized results, drives Scout and local capture, then hands
protected sources to analysis. Eligible references and approved Director
follow-ups settle before their parent closes. Release revalidates the
journal and cancellation state. See [STATUS](STATUS.md) for current limits.

## Historical V2 execution

Fresh source recovery assesses up to four retained sources before the first Gap Analysis,
then passes supported propositions, qualifications and failures back into adaptive searching.
Final analysis reuses those source checkpoints without repeating their model calls. Ranked
acquisition replaces failed candidates within its existing policy ceiling and usable-source
target. Extraction uses a bounded exact-sentence view with original snapshot numbering;
quotation membership and offsets are still checked against the immutable full snapshot.
Initial planning may consider bounded, deduplicated prior-run paper metadata from the same
database. Each new claim requires fresh retrieval/assessment; prior evidence is never admitted
by reuse. [Recovery record](../../.agent/plans/source-loss-recovery-2026-10-19.md) owns details.

The ownership and behavior below describe the live backend/frontend layout.
[STATUS](STATUS.md) owns current verification, installed/public-build provenance
and open acceptance gates. Use [the test map](../../tests/README.md) to locate
focused regressions for these owners.

Desktop quit closes backend stdin first, preserving Python's 90-second controller
drain. A single 150-second outer deadline covers every quit/startup-failure teardown;
startup itself is bounded at 30 seconds. POSIX acquisition launchers inherit the backend
group until Electron records and acknowledges ownership; only then can they detach/exec.
Dedicated POSIX groups or Windows child-handle and enclosing Job ownership constrain
escalation. Forced exit writes no research
completion or accounting changes; [the shutdown record](../verification/desktop-shutdown-2026-10-10.md)
owns timer behavior, crash recovery and native platform verification.

Renderer progress reads have per-request deadlines and a bounded consecutive-failure
allowance. Connection recovery preserves the selected run/database and last confirmed
snapshot. Navigation cancels reads; reconnect only reads saved state. Cancellation
has independent pending/confirmed/unknown presentation and is never replayed automatically.

## Runtime and module ownership

Standalone API lifespan owns cancellation/drain and owned-service retirement;
the CLI and desktop wrappers explicitly own their process exit and disable the
inner lifespan teardown. PDF parsing runs in an owned subprocess with an overall
deadline; frozen entry points dispatch that private worker before normal bootstrap.
Discovery, source preflight and physical model requests apply one monotonic network
deadline across DNS, connection, TLS, headers and body reads. Preflight redirects
and canonical checks share that budget. System DNS runs in an owned one-shot helper
with four concurrent slots, bounded input/output and a maximum 30-second resolution
budget within the caller's remaining deadline. Timeout kills and reaps the helper;
Windows attaches an owned memory-limited Job. Source and frozen dispatch use the
same helper; successful resolution connects numerically with original Host/TLS
identity. Model responses are streamed under a 16 MiB bound, and unknown usage
retains its full physical reservation.

Source HTTP connections bind validated numeric public addresses while retaining
original Host and TLS verification. The locked Node acquisition preload scopes
the same boundary to Wigolo HTTP/probe requests and intercepts Chromium context
requests. Each Chromium instance also owns a loopback HTTP/HTTPS forward proxy:
HTTP requests use the pinned fetcher; CONNECT and upgrade sockets resolve once,
connect to a numeric public address and verify their connected peer. CONNECT
preserves original end-to-end TLS. Loopback bypass, direct hostname resolution and
QUIC are disabled. Dedicated/shared workers remain available behind this proxy,
including socket paths outside Playwright's context router. Peer transports,
service-worker activation and unowned browser connections remain blocked.
Proxy requests/tunnels have byte and time bounds; browser close/disconnection and
failed launches close owned listeners/sockets. Unprotected local acquisition
services are rejected before HTML refetch. Historical snapshots retain their policy.

The installable distribution is owned by `backend/pyproject.toml`, with canonical
Python implementation under `backend/src/researchassistant/`. `tests/pyproject.toml`
configures workspace checks. Explicit discovery also includes installed historical
`agents`, `providers`, Python `frontend` and four module facades under `backend/src/`.
The console command is `researchassistant`; source, wheel and editable use the same code.

`researchassistant.common.resources` owns package resource access. All 18 historical
prompts remain byte-for-byte under `backend/src/researchassistant/prompts/`, and the
font/license remain under `backend/src/researchassistant/evidence/fonts/`. The build
hook retains exact backend configuration bytes at installed
`researchassistant/_distribution/pyproject.toml`, hashed as `backend/pyproject.toml`.
Installed source paths hash as the current `backend/src/...` paths. Frozen source data
uses that same directory layout and additionally binds executable bytes. This mapping
creates a new identity; no saved fingerprint is converted. Historical inspection/export,
prompt policies and immutable released hashes retain their meaning.

| Area | Owner |
| --- | --- |
| Provider-aware discovery, ranking, and durable retrieval | `researchassistant.contracts.discovery_v2`, `researchassistant.contracts.metadata_ranking`, `researchassistant.research.discovery_policy`, `discovery_capabilities`, `metadata_ranking`, `researchassistant.storage.discovery_store`, and `query_retrieval_store` |
| Fresh research orchestration | `researchassistant.research.v2_orchestrator.run_v3_production_pipeline`, `researchassistant.research.v3_coordinator`, `researchassistant.agents.v3_*` |
| Model catalogs and provider routing | `researchassistant.providers.model_profiles`, `researchassistant.providers.v2_routing`, `researchassistant.providers.v2_budget` |
| Historical research access | Neutral contract, storage and evidence readers; native provider execution and both orchestrator aliases are retired |
| Source snapshots, quotations, and trust boundary | `researchassistant.evidence.evidence_core` |
| Analyst scoring, drafting, and admission | `researchassistant.evidence.evidence_analysis` |
| Shared research, evidence, and run contracts | `researchassistant.contracts.model_contracts`, stage-specific `research_*` owners, and `model_evidence`; compatible exports in `model_research` and `models` |
| Search, neighborhood, retrieval, extraction and historical result data | `researchassistant.contracts.search`, `neighborhood_results`, `scraping`, `discovery_ranking`, `retrieval`, `extraction`, and `provider_results` |
| Pure query validation and persisted stage keys | `researchassistant.contracts.query_compiler`, `discovery_capabilities`, and `artifact_keys`; historical research compiler/catalog paths alias these owners |
| Typed persistence and read-only inspection | `researchassistant.storage.store` owns connection/session boundaries and compatibility; aggregate operations belong to the transaction/store owners below; schemas/migrations stay in `store_schema` |
| Historical contract decoding and released-text reconstruction | `researchassistant.storage.provider_history`, `historical_decode`, `researchassistant.contracts.historical`, `researchassistant.evidence.historical_render` |
| Saved neighborhood validation and shared metadata identity | `researchassistant.storage.neighborhood_store`, `researchassistant.common.discovery_identity` |
| Local brief exports and embedded-font PDF layout | `researchassistant.evidence.brief_export`, `researchassistant.evidence.pdf_render`, `backend/src/researchassistant/evidence/fonts/` |
| Desktop request lifecycle and views | `researchassistant.api.live_service`, `researchassistant.api.live_lifecycle`, `researchassistant.api.live_contracts`, `researchassistant.api.live_progress`, `researchassistant.api.live_history.py` |
| Local API assembly and renderer | `researchassistant.api.application`, `runtime`, `http_security`; compatibility `researchassistant.api.api`; root `frontend/` |
| HTTP routes and inspection/configuration projections | `researchassistant.api.routes.*`, `researchassistant.api.application_services.*`, `http_contracts`, `inspection_contracts` |
| Desktop shell and backend lifecycle | `desktop/main.cjs`, `desktop/backend.py`, `researchassistant.api.service_manager` |
| Native paths, settings, credentials, and locks | `researchassistant.platform_support.desktop_paths`, `desktop_settings`, `credential_store`, `file_lock`, and platform process helpers |

`contracts/` holds shared contracts, `research/` owns orchestration, `agents/` owns
stages, `providers/` owns adapters, `api/` owns HTTP/services and lifecycle views,
`evidence/` owns evidence and shared renderer/synthesizer logic, `storage/` owns
persistence, `platform_support/` owns host integration, `runtime/` owns CLI/application
entries and `common/` holds helpers. These are all backend-owned canonical modules.

Installed `models`, `store`, `cli`, `agents.*`, `providers.*` and
`frontend.*` alias their canonical module objects. The CLI script facade is
`backend/src/cli.py` after installation. Historical researcher and Analyst facades preserve
neutral evidence objects; historical retrieval remains available. Ordinary CLI/API
construction selects V3 for new runs and preserves the saved family on resume. The small typed `legacy_runner` injection boundary remains for externally supplied runners and lifecycle tests; no native historical executor is bundled.
The controller's older `runner` name remains a compatibility alias.

Historical read/inspection/export consumers use `storage.provider_history` and
neutral result contracts. They load neither historical execution nor its orchestrator
aliases, which are removed. Fixture execution uses `research.fixture_pipeline`;
read/data/error types live in their neutral owners. Cancellation persistence
belongs to `storage.run_cancellation`. Exact recorded policies, immutable release
text/hash checks and incompatible-resume behavior retain their prior meaning.

The [API ownership map](../verification/api-module-split-2026-10-10.md#file-and-route-ownership)
assigns the original 21 HTTP operations to seven application-local router factories. `application`
alone assembles middleware, errors and lifespan. `ApiRuntime` shares the existing lifecycle
coordinator; explicit I/O dependencies preserve compatibility replacement seams. Result
services materialize artifacts from one validated read snapshot, close it, then project
evidence/diagnostics. Imports construct no global controller or app; explicit legacy
`app`/`runtime` access initializes one lazy pair. All HTTP contracts remain unchanged.

The additional `/api/research/{run_id}/source-leads` operation reads one validated
same-run snapshot through `storage.source_leads`, closes it, then projects neutral
`contracts.source_leads` values. It supports unreleased runs, explicit unknowns and
bounded pagination without provider/model/capture work. Capture journal contracts
live in `contracts.acquisition_capture`; historical agent names re-export the same
objects. Brief, quotation, source-family and admission contracts remain unchanged.

Root ownership permits documented application/tool/document folders and required
configuration/transition launchers. The historical `.agents/PLANS/` path is retained.
All six reviewed contract/storage dependency exceptions have migrated; the baseline
is empty. Contracts have no provider/agent/research imports; storage has no agent or
research imports, including at call time. Storage intentionally retains provider URL
canonicalization and pure saved-response parsers. The
[dependency map](../verification/contract-ownership-2026-10-10.md#dependency-map-and-remaining-exceptions)
records those remaining seams. See [maintenance rules](CONVENTIONS.md#packaging-and-verification).

The model contract modules depend in one direction: shared contracts, then research contracts, then evidence/result contracts. Fresh v2 stages use the neutral evidence modules directly. Model-facing output schemas remain narrow; application identity and provenance travel in typed envelopes.

## Backend responsibility boundaries

[Prompt 13](../verification/backend-hotspot-split-2026-10-11.md) moves existing bodies
without changing policy, quotas, SQL, prompts or serialized records. Adaptive planning
and novelty belong to `agents.adaptive_planning`, physical execution/checkpoints to
`adaptive_execution`, typed state to `adaptive_handoffs`, and round summaries to
`adaptive_summary`. `v2_adaptive_search` owns budget-aware continuation and compatible
exports. Its wrapper passes the current persistence dependency into planning.

Round-4 authorization/reservations belong to `round_four_authorization`, planning to
`round_four_planning`, shared typed state to `round_four_handoffs`, summaries to
`round_four_summary`, and admitted-evidence reconciliation to
`round_four_reconciliation`. `v2_round_four` owns bounded scheduling and compatible
exports. The four-round ceiling remains unchanged; no Round 5 is introduced.

Storage keeps operations together by transaction and aggregate responsibility:
`portfolio_transactions` owns portfolio/source-family/trail batches,
`evidence_transactions` owns snapshot/quotation/Ledger integrity,
`v2_transactions` owns immutable v2 aggregates and their atomic projections,
`model_accounting_store` owns reserve/finish accounting,
`legacy_planning_store` owns retained planning/retrieval aggregates,
`run_state_store` owns manifest/governor/cancellation persistence,
`checkpoint_store` owns stage checkpoints, and `store_types` owns shared codecs/errors.
Public `store` wrappers retain signatures and resolve the connection factories at
call time. No transaction is distributed between owners or workers; commit, rollback,
replay, close, conservative unknown exposure and read-only boundaries are unchanged.
`store_schema` remains the sole schema/migration owner.

Research contracts are owned by `research_policy`, `research_planning`,
`research_discovery`, `research_acquisition`, `research_coverage`, `research_gaps`,
`research_round_four`, `research_selection` and `research_historical`.
`research_coverage` owns shared Gap identity and continuity validators; stage dependencies
are acyclic. The old `model_research`/`models` paths re-export the same class objects.
Moved classes retain historical qualified identities and serialized shapes. Historical
execution remains one globals namespace to preserve its restart and replacement seams;
deeper slicing of that inactive state machine is deferred.

## Renderer features and API types

Root `frontend/app/page.tsx` composes navigation/modals and the owners under
`frontend/features/`: preferences/configuration, research start/poll/cancel,
history selection and result/evidence/trail reads. Feature views retain the current
settings, disclosures, native dialog focus/keyboard and reduced-motion behavior.
History/configuration request IDs and polling disposal/abort protect view ownership;
result/trail reads also abort when their keyed result mount leaves. Discovery leads,
source previews and admitted Ledger evidence remain separate presentation sections.
Preferences must hydrate successfully before edits or new-run submission; failed reads
offer retry. History import owns its completion and changes only the database selection
while preserving newer settings. Credential inputs and duplicate actions are guarded
while pending. Explicit configuration refresh reads the latest committed model selection,
and both automatic and explicit responses must still own that selection.

`frontend/scripts/generate_api_contracts.py` derives renderer wire types from backend
OpenAPI, supplementing freeform/wrap-serializer contracts from existing Pydantic
models. The catalog has an explicit HTTP display DTO. Supplemental definitions use
isolated schema references so research errors cannot bind to HTTP input errors.
Generated types stay under `frontend/lib/generated/`; schema drift and real
offline response compilation run before browser checks in independent frontend CI.
The six shared offline smokes use the locked Playwright runtime without frozen
Python/Electron builds. Desktop CI retains native packaging checks. See the
[renderer record](../verification/renderer-split-2026-10-10.md) for module mapping,
contract parity and race coverage; static export does not verify signed delivery.

## Source discovery v2

The [source-discovery plan](../../.agent/plans/source-discovery-v2-2026-10-05.md) records all six phases. Fresh Planner/Search Agent handoffs contain bounded concepts; application lanes and `query_compiler` own native syntax, IDs and executable settings. Round 1 and authorized adaptive/Round-4 searches share `query_execution`, which freezes compiler/prompt/schema/mode/configuration identity and reserves each physical request in immutable `v2_artifacts` before transport. `discovery_store` owns physical starts/completions; `query_retrieval_store` owns resumable parsed pages and independent immutable parser receipts, without schema migration. Provider adapters observe every page, retry and metadata request; PubMed summaries bind primary IDs/response hashes. Completed pages do not replay; parser receipts reject substituted candidates. Terminal empty/repeated/no-new-result pages remain terminal on resume, and unknown outcomes retain exposure and stop further requests. Metadata depth defaults to 50 and choices include 10 and 20, subject to at most three physical attempts and lower provider/run budgets. Executable pagination is bounded by provider: 20-result lexical pages for OpenAlex and arXiv, up to 50 semantic OpenAlex results in one request, PubMed's two physical requests per complete page, three 10-result SERP Search pages, and Exa's auto-search cap of 25. Exa reserves $0.02 for depth 20 and $0.03 for depth 50 within the unchanged $0.18 /18-request ceiling.

`metadata_ranking` ranks normalized discovery metadata deterministically and emits a typed sidecar with common signals, stable work/lane identity and rationale. Search direction remains provenance; support/challenge relationship is not inferred from it. Missing metadata is neutral and identity conflicts remain visible. Ranking work keys use DOI/URL anchors. Historical clustering retains its normalized-title/DOI/URL equivalence; fresh clustering prevents title or unidentified-record bridges from merging contradictory DOI/provider-ID anchors. Source-family identification is unchanged. Scout selection applies stable lane fairness under the 60-item/round cap, sends at most six candidates per newly frozen batch (recorded historical sizes remain unchanged) and makes at most two attempts per batch, further constrained by model exposure. `agents.v2_acquisition` receives the ranked shortlist, capped at 60 clusters/round for current product runs (up to 30 per enabled direction) and lower when provider or run budget requires; it does not convert a rank into evidence. Fresh acquisition Probe v3 and Source Selection use deterministic exact preview v2 from owned immutable snapshots. Lexical/structural windows prioritize substantive claim-aware content; capture usability and claim relevance remain separate. Historical Probe v1/v2 and selection-v1 retain their original dispatch and serialization. Complete selection input plus adapter overhead is capped at 24,000 tokens using an audited direction-fair whole-source shortlist, with explicit omissions retained in the full pool and queue. Typed preview diagnostics, metadata rank and final selection rationale are distinct in read-only trail presentation. New executable prompt/schema/policy identities are bound in the discovery fingerprint; no preview enters evidence admission. Acquisition, immutable snapshots, exact extraction, Analyst and deterministic admission remain the evidence boundary. Existing prompt/fingerprint histories and explicit legacy paths retain their meaning; incompatible fresh resumes require a new run, and a legacy selector cannot bypass a fresh binding. Read-only inspection owns one validated snapshot. No schema migration or new model stage is added.

`seed_expansion` offers owned scholarly seeds from current discovery/acquisition previews to
subsequent authorized adaptive rounds. `providers.openalex_neighborhood` resolves exact
OpenAlex IDs/DOIs and reads one bounded reference, citing or related batch/page. Graph actions
consume ordinary lane slots and the shared OpenAlex physical-request/cost ceilings. Typed
neighborhood response/checkpoint/selection artifacts live in existing `v2_artifacts`; exact
response replay rejects forged parser or raw metadata and never repeats unknown starts.
Seed/neighbor/run limits are 3/10/30 with one hop, subordinate to all existing budgets.
Fresh seed policy v3 charges completed graph responses to shared text/graph retention and
replays exact bytes at their original physical request limit before current acceptance caps.
Prior seed-policy dispatch and historical defaults remain unchanged; see the
[limit investigation](../verification/citation-expansion-limits-2026-10-09.md).
Seed slots deduplicate known DOI/provider-ID aliases before the cap and at storage insertion.
Resolved seed IDs remain visited, preventing DOI-only seeds from reappearing as neighbors.
Graph provenance carries the actual action with null query text through common normalization,
Scout, acquisition, selection, extraction and Analyst/admission. Read-only trails expose it
as discovery metadata and diagnostics count graph actions separately. No additional model
stage, migration or evidence gate is introduced.

Ordinary API/desktop/CLI requests freeze product policy v3 through `product_discovery`:
metadata depth 10/20/50 (default 50), paper expansion enabled, lexical scholarly search.
Automatic chooses lexical once; semantic applies only to selected OpenAlex. The existing
sources-per-direction target separately limits acquisition (5/10/20/30, default 20), under the
current 60-cluster round cap (30 for each enabled direction).
Direct-v2 callers may pass `ResearchControls`; omission retains the preceding direct policy.
Legacy-injected execution excludes the new controls. Historical absent optional fields remain
absent, while changed fresh configuration rejects resume. Preflight uses the actual conceptual
Planner prompt/schema and adapter overhead. Read-only diagnostics derive separate logical,
physical, retained, work, shortlist, usable-capture and admission counts from owned artifacts;
seed-derived counts include accepted completed expansion edges, while raw hits retain exclusions.
historical unknown counts remain unknown. Trails expose compiled depth/query and exact previews.
The separate synthetic evaluation reuses production compilation/ranking, fake seed transport
and acquisition/preview without changing historical quality metrics or asserting live quality.
Graph fixture attribution and acquisition URLs use exact provider/work IDs, never shared titles.

## Research execution

The approved [ALPR equity repair](../../.agent/plans/alpr-equity-run-fixes-2026-10-02.md) versions fresh Probe usability and post-analysis terminal status. Unusable captures do not enter source selection. The final evidence/coverage outcome is computed after admission and included in new releases; an earlier source-pool search decision does not establish evidence sufficiency. Historical Probe-v1 and assessment-v1 artifacts retain their parsing, rendering and hash behavior. Reassessment does not automatically extend search or budgets. Display-only archive lineage and PDF-title fallbacks preserve source identity and captured metadata.

The approved [private-surveillance repair](../../.agent/plans/private-surveillance-run-fixes-2026-10-02.md) versions fresh Analyst/admission behavior so evidence relationship is independent of search direction, while enabled-lane provenance remains mandatory. A deterministic post-analysis assessment supplements the pre-analysis search decision; it does not prove the claim or automatically extend research budgets. Historical policies and artifacts retain their original meanings.

New V3 runs use the page-based flow described above. The Director may review evidence while searches and source processing continue. A measured invalid Planner, Director or Search Agent response can receive one separately funded retry. An invalid Director decision cannot authorize a new search. Independent pages can finish before the next review.

### Historical V2 pipeline

Saved V2 runs follow this pipeline.

```text
claim and enabled directions + frozen run configuration
  → initial plan → metadata discovery, normalization, clustering, Scout
  → independent acquisition → immutable source snapshots → deterministic Probe
  → bounded gap analysis and authorized adaptive search
  → complete survivor pool → Source Selection model stage
  → deterministic recommendation and budget-derived priority
  → exact extraction → Evidence Analyst → deterministic admission
  → typed admitted-evidence projection → deterministic synthesis and validation
  → rendered result and release hash
```

The historical V2 model stages are Planner, Scout, Gap Analysis, Search Agent, Source Selection, exact Extractor, and Evidence Analyst. Each has an explicit selectable route from GPT-6 Luna High/XHigh, MiMo v2.6 Pro/Flash, GPT-6 Sol High, and GPT-5.6 Terra High. Scout and exact Extractor default to Luna High; the other stages default to Luna XHigh. The default model budget is $0.20 and can be selected up to $20. Route, effort/thinking mode, price cap, stage allowance, and selected model are frozen into run identity. Historical Standard runs retain their prior routes and persisted identities. See [model settings](../model-settings.md) for the supported catalog.

Each physical model attempt reserves calls, tokens, and conservative cost before transport. Failures and retries count. Unknown outcomes retain reserved exposure; absent usage is never treated as zero or refunded. Existing global ceilings are 160 calls and 500,000 tokens, with lower configured limits supported. Search and acquisition have separate limits. No synthetic per-call subscription price is added.

Deep analysis uses a rolling set of independent ready source tasks in the saved pending
priority order, shared by initial final analysis and post-analysis backfill. Extraction
and Analysis now have independent queues and limits: 4–6 extraction tasks and 5–8
Analysis tasks, controlled by the single typed `providers/run_scheduler.py` policy.
Persisted extraction outputs under existing source dispatches durably identify pending
Analysis. Failed extraction takes terminal bookkeeping without entering that queue.
The source ownership ledger protects the complete remaining allowance through both
stages and their ready queues until durable source settlement, without reserving the
source twice. Settled actual usage (or unknown reservations) replaces that hold. Live
provider snapshots and atomic physical reservations remain authoritative ceilings.

The same run owner controls Scout (4–6 batches) and Capture (4–6 source tasks).
Continuous full utilization and two ready waiting tasks permit one-slot growth after
25/5/7/13 seconds for Scout/Capture/Extraction/Analysis, respectively. Downstream
waiting counts of 8/8/10 block upstream growth, not draining. Demand below the control
limit for 30 seconds lowers it to at least the initial limit without cancellation.
Stage events, capacity changes and a two-second fallback tick recalculate demand;
monotonic timers are transient. Planning/Gap/Search planning/Selection remain logical
single decisions. Model admission is shared across all routes/attempts at ten requests,
with pending Planner/Gap priority and rotating remaining stages. Explicit overload
halves the affected provider capacity, waits at least 30 seconds (or longer Retry-After),
and restores at most one slot per successful 30 seconds. Fresh stage/Analyst intents
are written after capacity admission; context-local callbacks are outside saved identity.
The physical slot is released before completion-accounting writes. Capture has a
separate shared six-transport ceiling and acquisition-service capacity/backoff; service
admission precedes fresh capture-attempt journals. Parked service/browser work releases
its transport and
the single-browser constraint remains. Bounded transient diagnostics distinguish ready,
running, capacity-waiting, admitted and actual physical usage, without tick artifacts.

Versioned `rolling-v1` dispatch slots bind the queue, discovery/acquisition input and
snapshot before launch; terminal source results are saved before futures settle.
Aggregate execution history follows frozen dispatch order, with reused early waves
first, rather than completion order. Stage journals retain known outputs and consume
unknown attempts without replay. Workers do not share SQLite connections or mutable
handoffs. Cancellation stops new dispatch, checks between source stages, drains active
work and durable writes, and writes no aggregate completion.

Before Scout finishes, early assessment may assign at most half its existing source
capacity (rounded down, minimum one for positive capacity). The rest remains reserved
for later Scout results. Only ranked Retrieve candidates enter that frontier; pending
higher-ranked captures protect slots while ready candidates may use unreserved slots.
After Scout finishes the remaining ranked allowance opens. Source-local discovery and
capture inputs are saved with each assignment, including snapshot ownership. Early
findings use durable assignment order; fuller late mirrors cannot alter started inputs.
Existing capture reservations and explicit pending-capture Gap inputs remain; adaptive
limits change scheduling without enlarging the early source allowance. Source/executable identity changes require fresh runs; historical
artifacts retain their original meaning.

Discovery may use configured OpenAlex, arXiv, PubMed, Exa, and SERP lanes. Crossref is identity metadata only. Search snippets, abstracts, recommendations, and Probe passages are not admitted as factual evidence. Acquisition and fallback behavior stay bounded by their existing policies.

## Evidence and persistence invariants

Approved review repairs retain each query's own search direction in versioned
selection provenance, while evidence relationship remains an independent Analyst
judgment. Discovery/ranking and acquisition/audit completions commit together;
Round-4 facts/completion and historical Reviewer admission/checkpoints also commit
atomically. Older partial records reuse validated original facts/timestamps. A legacy
ranking-only prefix lacks saved Scout decisions, so explicit recovery uses the
existing ranking fallback with zero new Scout calls and unchanged physical exposure.
Fresh exact extraction carries numbered source offsets through context validation;
recorded old quotations retain their prior splitter and bytes. Native evidence browsing
hash-checks source text and validates quote/approval links, reporting unsafe records
individually while retaining valid historical neighbors and batched reads.


- Internal stage handoffs are strict Pydantic models. JSON is used at persistence, API, logging, and export boundaries.
- Exact claim, directions, providers, model routes, prompts, schemas, policy identities, budgets, and executable identity govern resume. A mismatch requires a new run. Historical records are never relabeled as v2.
- Source snapshots, Ledger records, and final artifacts are immutable. Acquisition preserves original/final/canonical URL and independently verified media provenance; unknown historical provenance is not invented.
- Supplemental evidence joins the saved run/claim, source Ledger links, quotation and released synthesis fields before display. The historical approved-claim-text field retains its exact-quotation meaning. Terminal controller caches prompt a bounded persisted-state reread and cannot supply a vanished run's released content.
- Quotes must be exact ordered passages from stored normalized text with verified hashes, offsets, context, and boundary markers. No fuzzy repair, paraphrase, padding, or source substitution is allowed.
- Evidence Quality and Claim Fit are separate 1–5 axes. Both must pass admission policy. Admission checks structure, provenance, and policy; it does not independently prove entailment. Fresh synthesis and final validation are deterministic and do not call a Reviewer.
- The approved discrimination-run repair versions new Analyst/admission policy to exclude unrelated material from claim evidence. Historical unrelated records retain their original policy and remain readable. Exact extraction renders one complete numbered snapshot under the untrusted-source boundary; quotation assembly still uses the original immutable text. Per-source cap blocks are distinct from run-wide budget exhaustion and allow analysis of remaining sources.
- Round 4 requires completed non-degraded Round 3 and typed Governor authorization. It is bounded to two provider lanes and two queries per lane per enabled direction; there is no Round 5.
- A database-scoped `.mvp5.lock` covers the fresh run. Cancellation is cooperative at existing stage/provider boundaries; an in-flight provider request may reach its deadline and remains conservatively accounted.

Writable databases use schema 19. Earlier migrations follow the [database-review plan](../../.agent/plans/database-review-2026-10-03.md) and [approved review fixes](../verification/full-review-fixes-2026-10-15.md). Migration 15 adds nullable cache-write tokens and usage cost basis to route attempts; migration 16 protects same-run ownership and referenced keys during updates. Migration 17 adds measured history and native evidence indexes. Migration 18 widens only v2 admission rounds to four, preserving rows, triggers and indexes. Migration 19 adds a separate run identity, journal and finding projections for V3 work. Read-only inspection retains compatible schema 7–19 support. Writable run/resume owns the established migration behavior. History, status inspection, and export use validated read-only sessions and never create or migrate a database. Each public history/status/inspection/trail/browser/export request pins an explicit read snapshot before validation and uses one validated connection. Borrowed transactions remain caller-owned. Locally owned snapshots end before export layout; connections and live validation results are never cached. New requests open and validate the file again, including replacements at the same path. SQLite uses a one-second busy timeout by default. Writes to the active database during overlapping Scout, capture, and initial assessment use a five-second busy timeout. Contention diagnostics remain retryable, and SQLite operations are never replayed by the application. Existing WAL databases remain readable; writable initialization retains the default rollback-journal policy without switching existing modes.

During V3 research the retained database lock encloses one SQLite owner thread
and its run-scoped connection. Matching checkpoint, live status and source reads
detach committed rows from one transaction before replay. Independent history,
inspection, export, cancellation requests, import and recovery keep their existing
validation boundaries. A private temporary index locates budget starts by prompt
family and stage. A temporary insert trigger maintains it transactionally, while
forecasting still reads and verifies the original journal rows and completions.

All path-based point readers share a noncreating SQLite `mode=ro` boundary; full schema validation stays at public inspection boundaries. Caller-owned connections retain their row factory, pragmas, transaction and ownership. Historical decoding uses explicit recorded contracts for the verified August Ledger, legacy researcher and prior-policy v2 families. It verifies available provider, artifact and snapshot hashes, retains original values and reports unknown/unsafe records individually. Inspection-only types cannot authorize fresh admission or release; source/executable/provider-policy resume gates remain strict. Released-text reconstruction must match the original stored hash. Native pending evidence does not match approval/rejection filters; those filters match an explicit outcome at either Analyst or Reviewer stage.

V2 running/partial snapshots return their computed discovery diagnostics, retaining unknown
historical fields and using the same validated read-only source as progress/accounting.
V2 progress counts every persisted acquisition provider attempt across rounds 1–4, including failures and fallback calls. Cluster direction mapping determines assignment; unknown or conflicting ownership has a separate unassigned aggregate. Acquired sources and usable survivors remain distinct metrics. PDF exports materialize the verified released text and close read sessions before layout. ReportLab wraps and paginates text using bundled GNU Unifont 15.0.01 under its OFL license. Unsupported glyphs or complex shaping fail explicitly with Markdown and, when XML permits the text, DOCX alternatives. DOCX rejects XML 1.0-invalid characters before creating the output file; released text is never stripped or rewritten; export metadata retains the original released-content hash. A new desktop build must include the pinned dependency and bundled font assets.

The [database-review lifecycle phase](../../.agent/plans/database-review-2026-10-03.md) adds verified private SQLite recovery copies before writable upgrades, bounded retention after success, and explicit CLI restore into new paths. Current-schema initialization performs validation without schema writes or backups. Fresh-v2, retained legacy execution and imports share the database sidecar lock; retained synchronous ownership prevents nested acquisition. Cancellation only persists a request and leaves the worker's lock held through its write path. Shared non-mutating preflight derives required objects from executable migration boundaries and validates physical, foreign-key and same-run integrity before source writes. Current schemas are never repaired implicitly; recognized historical upgrades retain verified backups under the same lock. Source-derived tests cover writable versions 1–19; public read-only inspection still rejects 1–6. Native evidence browsing batches selected candidate relations in 500-key chunks and decodes each selected snapshot once. Imported copies and default storage folders use POSIX owner-only permissions or protected Windows owner/SYSTEM ACLs. Windows private-directory leaves reject reparse points; [Prompt 17](../verification/windows-ci-durability-2026-10-13.md) records native Server 2025/NTFS privacy and process-crash checks, with physical power-loss durability explicitly unverified.

Desktop credentials use macOS Keychain or Windows Credential Manager. Secrets stay out of logs, SQLite, exports, browser storage, and child-process arguments. OpenAlex and optional PubMed API keys are sent to their respective upstream services in HTTPS query strings. Automatic `.env` and shell-profile loading are not permitted. The application uses owned process groups/jobs for cleanup.

Detailed current rules for quotations, evidence admission, retry/accounting limits, Round 4 authorization, persistence compatibility, and resume identity are in [Research invariants](../research-invariants.md).

Physical-call completion artifacts separately preserve cache-write tokens and cost basis and remain the authority for v2 budgets. Route-attempt projection now preserves those fields through reservation, completion and replay without rewriting immutable artifacts or completed charges. Reservation and completion bind immutable attempt identity under SQLite write transactions; unknown or still-running usage keeps conservative exposure. Absent historical write counts or pricing bases remain unknown. Saved briefs and release hashes are not regenerated.

## Current release boundary

macOS is the first release target. Windows public release remains deferred; current Windows CI/native evidence is bound to the exact revisions and Server 2025/NTFS platform in [Prompt 17](../verification/windows-ci-durability-2026-10-13.md). Consumer Windows acceptance and physical power-loss durability remain unverified. The unsigned Mac candidate has not passed live-quality acceptance, clean-machine installation, minimum-OS verification, signing, or notarization. The five-submission live-test allowance is exhausted and requires new explicit authorization before more paid research. See [STATUS](STATUS.md) and [desktop operations](../../desktop/README.md).

The exact preceding architecture is preserved in the [source-query planning archive](https://github.com/francis-chen0405/ResearchAssistant/blob/archive-2026-10-23-docs-baseline/docs/archive/2026-10-07-source-query-planning-state/ARCHITECTURE.md). The [2026-09-26 archive](https://github.com/francis-chen0405/ResearchAssistant/blob/archive-2026-10-23-docs-baseline/docs/archive/2026-09-26-maintenance/ARCHITECTURE.md) retains the earlier full module inventory and historical invariants; the [archive index](https://github.com/francis-chen0405/ResearchAssistant/blob/archive-2026-10-23-docs-baseline/docs/archive/INDEX.md) lists all replaced documents. Current implementation facts remain separate from release evidence.

HTTP request-validation errors keep the redacted string detail envelope. Application
assembly publishes that DTO only on request-validation routes before router inclusion;
generated types distinguish it from research validation errors.

Physical discovery completions must match the exact start named by their attempt ID.
Audits, counters and completion replay share that read-only check; incomplete requests
remain unknown and retain their conservative exposure.

Cached production/final resume results verify the original released-text hash and
saved run/claim before returning content or reasserting terminal state. Completed
Gap Analysis/selection preserve their original recorded budget snapshots; all new
work uses current physical accounting. Exact source/settings compatibility remains required.

Intermediate adaptive/selection checkpoints retain original saved timestamps on
restart. A committed selection-status result restores its missing completion marker.
Previously completed Round-3 authorization is verified at its original decision time;
remaining work still uses current durable physical accounting and cancellation.

Analyzer admission and its source checkpoint commit on one owned SQLite connection
and transaction. The compatibility writer remains public; recovery validates an
older relational-only prefix and reuses its original timestamps. Fresh selection
and shortlist v3 retain up to 100 sources across four rounds; prior selection v1/v2
and shortlist v2 retain their 75-source meaning. The 24,000-token model-input cap,
queue protection and all physical/token/cost ceilings remain authoritative. CLI
configuration validation diagnostics expose safe owned field labels without input
values, validator context or untrusted extra-field names.

## Approved bounded-stage recovery and relationship wording — R53–R55

The agent-owned `v2_stage_checkpoint` module stores immutable Scout round plans,
Gap Analysis inputs, attempt intents and typed outcomes through existing generic
artifact storage. Exact prompt/input/schema/route hashes and per-attempt IDs bind
replay to the original request. Completed outcomes keep their dates and consume
no new provider call; an intent without an outcome fails closed and retains its
physical reservation. Stage-local two-attempt caps survive restarts. Scout ranking
quotas and Gap Analysis's original budget snapshot are retained; the physical
provider remains the authority for current global admission. No schema migration
or change to scoring, research budgets or historical artifact bytes is involved.

Fresh deterministic synthesis v2 projects each current admitted source's validated
relationship independently of its search direction. Strong finding labels follow
that relationship; partial/weak/scope warnings retain their existing policies.
Validator v4 binds the fresh templates to their source assessments, and relationship
templates require Analyzer admission. Absent optional relationship fields serialize
exactly as before; recorded v2/v3 validators and old synthesis text/hashes remain
readable and reconstructible. Source identity changes require a fresh research run.

Approved R56–R57 extend bounded request journaling to Source Selection and the
initial Planner. Selection freezes its exact shortlist, original budget and complete
input estimate before dispatch; its two-attempt cap and known recommendations survive
restart without subtracting completed exposure twice. New physical work still uses
current durable accounting. Initial planning retains one intent, its typed result and
original plan timestamp. Valid older relational/artifact publication prefixes are
reconciled without replacement model calls; contradictions fail closed. Generic
immutable artifacts carry these private checkpoints without a schema migration.

## Compact selection and retained-paper identity — October 21

Fresh selection uses `compact-selection-v1`: bounded source metadata and at most
320 UTF-8 bytes of exact preview spans per source, including snapshot references,
character offsets, capture/truncation flags and omission disclosure. Complete
selection provenance stays in immutable local input checkpoints. The existing
24,000-token native-input estimate, considered/omitted shortlist audit, output-ID
validation, protected queue and physical/token/cost limits remain authoritative.
Recommendations remain provisional until claim-specific evidence assessment.

`retained-paper-identity-v1` groups retained locations only with consistent DOI
anchors and matching normalized full titles within one search direction. DOI anchors
come from provider metadata, recognized publisher URLs or a title-bound PMC article
header; body references and title-only matches cannot establish identity. The earliest
round keeps its assessment identity; readable capture length selects within that round.
Every member URL, snapshot ID/hash and DOI basis remains in the audit. Original
snapshots and quotations are preserved; alternate locations are displayed as one paper.

Read-only dispatch diagnostics distinguish unknown dispatched calls from subsequent
queries blocked before dispatch using validated physical attempts and retrieval
receipts. Historical receipts are not rewritten. An unknown outcome still freezes
further dispatch and retains its reservation; no automatic retry or refund is added.


## Evidence-grounded follow-up input

`agents.followup_context` projects saved observations into the optional typed runtime
context on Search Agent input. It shares one implementation across adaptive planning,
post-analysis follow-up and Round 4. At most six gaps receive three query/source
examples each; findings/requirements are capped at 500 characters and two limitation
excerpts at 300 characters each. Three unassigned assessed examples retain ambiguous
source-level observations without inventing a gap association. Omission counts and
clipping flags accompany bounded samples. Source IDs, query/operation/attempt IDs,
snapshot IDs and acquisition attempt indexes retain provenance. Discovery targeting
is a lead, never an evidence relationship. Only explicit coverage assessment records
establish a conflict in this projection.

`followup-planning-input-v1/round-N` freezes the complete projected input, original
provider budgets, lanes/offers, modes, previous compiled queries and composed prompt
before dispatch. Its canonical hash excludes transient Gap invocation/resume fields.
Resume consumes that saved input without rebuilding it from later captures or budgets;
current physical accounting still admits new work. Runtime guidance adds the
`-gap-followup-v1` version suffix and binds the composed prompt hash without modifying
historical prompt resources. Existing executable identity gates remain authoritative.
Round 4 retains its authorization and single Search Agent call, with immutable intent
and typed outcome before aggregate publication; unknown outcomes cannot repeat.
