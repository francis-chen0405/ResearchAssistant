# ResearchAssistant V3 — continuation prompt and decision record

I'm Francis. Continue the ResearchAssistant project from this handoff. Be candid about which ideas will improve the product, which add latency or complexity, and what remains untested. I want a substantial upgrade on the scale of V2 introducing multiple research rounds. The goal is to find better **sources and exact, usable quotations that support or challenge the precise claim I entered**, according to the direction I selected.

## Start here in the new chat

Use this document as the latest scope. The earlier `docs/proposals/researchassistant-v3.md` is background research. Later discussion superseded its proposed independent branches, cross-source analysis, synthesis emphasis, interface changes and build order. Keep its useful measurements and references.

The last conversation was research and design. No application code, settings, saved runs or installed app were changed. The earlier proposal and this handoff are uncommitted project documents. At handoff the checkout was on `master` at `6741019` in `/Users/francischen/Documents/GitHub/ResearchAssistant`. Check the live tree again and preserve existing work.

The catalog and published model capabilities were checked in a follow-up. Use the confirmed model lineup below and the staged implementation plan. Recheck provider documentation before shipping. Follow my next message for which phase to implement. This handoff alone does not request a whole-product rewrite, paid runs, a release, a commit or a push.

## Latest request — models and Settings

I want **one model selector followed by one reasoning-level selector** for each stage. Make the settings clean, easy to scan and easy to change. I do not want a giant list repeating every model name for every reasoning level. I explicitly removed the general results-interface redesign from the V3 feature list. The Settings redesign is still wanted.

| Model | My request | What remains to check |
|---|---|---|
| GPT-6 Luna | Keep it and expand from High and XHigh to the full supported range from Low through Max | Five requested levels documented. Check account access if authorized |
| GPT-6.2 Sol | Add it with the full supported Low through Max range | Five requested levels documented. Check budget compatibility and account access if authorized |
| GPT-6 Sol | Remove from the fresh-run picker | Preserve historical records and compatibility |
| GPT-6.1 Terra | Add for new runs with Low, Medium, High, XHigh and Max | Check budget compatibility and account access if authorized |
| GPT-5.6 Terra | Remove from the fresh-run picker | Preserve historical records and compatibility |
| MiMo v2.6 Pro and Flash | No removal requested | Keep existing behavior unless I change the scope |

**Confirmed by Francis — GPT-6.1 Terra replaces GPT-5.6 Terra for new runs.** Keep existing stage defaults and preserve the original model identifiers in saved runs. Access for my particular API project has not been tested.

### Official API check and budget implications

Checked December 11, 2026 (Pacific time). The [OpenAI model catalog](https://developers.openai.com/api/docs/models) lists the five requested levels for all three models. Display **Low, Medium, High, XHigh, Max**. For the current Chat Completions adapter use `reasoning_effort` with the literal values `low`, `medium`, `high`, `xhigh`, `max`. Max and XHigh are distinct. Omit None from this requested range. Luna and Terra also support None, while Sol rejects it. See the [reasoning guide](https://developers.openai.com/api/docs/guides/reasoning).

Standard short-context USD per million text tokens, from the linked model pages:

| Model and documented API ID | Input | Cached read | Cache write, standard short retention | Output |
|---|---:|---:|---:|---:|
| [GPT-6 Luna](https://developers.openai.com/api/docs/models/gpt-6-luna) • `gpt-6-luna` | $0.10 | $0.01 | $0.125 | $0.50 |
| [GPT-6.1 Terra](https://developers.openai.com/api/docs/models/gpt-6.1-terra) • `gpt-6.1-terra` | $1.00 | $0.05 | $1.25 | $5.00 |
| [GPT-6.2 Sol](https://developers.openai.com/api/docs/models/gpt-6.2-sol) • `gpt-6.2-sol` | $2.00 | $0.10 | $2.50 | $10.00 |

The model pages list Chat Completions. The current adapter sends JSON mode without tools. Test that specific request shape per model. Project access, exact response behavior and live pricing were not tested with paid calls. The published long-context multipliers above 272,000 input tokens are 2× on input/cache rates and 1.5× on output. Check retention-specific cache-write pricing before making assumptions about longer retention.

**Budget issue to address before enabling new routes.** The existing policy applies the conservative output cap to the full configured completion allowance before a call. Carrying the same 1.5× long-context output margin into GPT-6.2 Sol would reserve $15 per million output tokens. Gap Analysis and Evidence Analyst each allow 16,384 completion tokens. That makes $0.24576 for the output portion of a single reservation, before input, versus the default $0.20 for the entire model run. This is a conditional reservation estimate, not an actual bill. Changing effort to Low alone does not lower the configured ceiling. Under the same policy Terra would reserve $0.12288 and Luna $0.012288 for that output allowance. Downstream protection can restrict other stages too.

Keep defaults unchanged. Show a specific stage warning when the selected budget cannot cover its reservation. Offer an explicit model or budget change. Do not automatically raise the budget, reduce output ceilings or weaken the protection. Test any more precise request-specific cap separately against actual input limits, cache retention, retries and unknown outcomes.

### Settings implementation sequence

1. **Catalog and compatibility.** Separate choices offered for new runs from historical identifiers used for decoding. Verify the frozen per-stage choice, provider payload and reservation arithmetic for each model and effort. Test that new runs offer GPT-6.1 Terra at all five requested levels and that saved GPT-5.6 Terra runs remain readable.
2. **API and UI.** The internal model options already include physical model and effort. The public `ModelOptionDisplay` currently omits both. Add structured model identity, display name and effort to the API projection in `api/http_contracts.py` and `api/application_services/configuration.py`. Regenerate clients and align the local fallback. Group options by model in the renderer and persist the valid combined ID. Keep MiMo's fixed thinking behavior.
3. **Preflight and regression tests.** Check the actual reservation path in `providers/pricing.py`, `providers/v2_routing.py` and `providers/v2_budget.py`. Include the $0.20 Sol case, old saved settings, all seven selectors, unsupported effort rejection, mocked JSON payloads, app restart, keyboard navigation, narrow layout and unchanged history. Do this independently of V3 retrieval changes.

### Model and reasoning controls

- Keep per-stage customization. Present each model once. Show only valid reasoning choices for the selected model, ordered by effort. For fixed-mode models, show the fixed setting or hide the second control. Avoid invalid combinations.
- “Low to Max” means the entire supported range. Check official OpenAI API documentation and actual provider capabilities before implementing. Do not assume that Max is a literal API parameter, that XHigh and Max are equivalent, or that a ChatGPT model is API-accessible. Surface any discrepancy explicitly. Never fake support, silently substitute another model or invent prices.
- Preserve the current stage defaults unless we decide to change them. Preserve a compatible effort when switching models. If it is unavailable, show the chosen valid fallback before saving. Explain affected saved preferences when retiring a model. Avoid automatic upgrades to expensive routes.
- Design suggestion, still open to refinement — a compact table with Stage, Model and Reasoning columns, aligned controls, clear provider requirements and visible budget warnings. Keep keyboard navigation, readable narrow layouts and light/dark themes. Optional bulk changes or presets were not requested.
- Keep the backend catalog authoritative. The renderer can group existing valid combinations by provider and model and map the selected pair back to a stable choice ID. Keep API, CLI, desktop, saved preferences, configuration validation and outbound request payloads consistent. Never rely on parsing display labels.
- Verify route-specific input, cached input, cache writes, output, reasoning, long-context pricing, response limits, structured outputs and conservative reservations. Preserve the user's configured cap and preflight checks. New higher-effort settings can change cost and latency even if defaults remain unchanged.
- Test saved and retired choices, invalid pairs, per-stage isolation, actual mocked transport payloads, price and budget boundaries, UI persistence, accessibility, offline history/export, unchanged active runs and incompatible resume rejection. Preserve old identifiers for reading history. Do not rewrite past charges.

### Current code map for Settings

At the inspected revision the seven active model stages and defaults were as follows.

| Stage | Default |
|---|---|
| Planner | GPT-6 Luna XHigh |
| Scout | GPT-6 Luna High |
| Gap Analysis | GPT-6 Luna XHigh |
| Search Agent | GPT-6 Luna XHigh |
| Source Selection | GPT-6 Luna XHigh |
| Exact Extractor | GPT-6 Luna High |
| Evidence Analyst | GPT-6 Luna XHigh |

Reviewer and synthesis have no fresh-run model selector. The existing selector is one flat list per stage. The current reasoning field is restricted to `high`, `xhigh` or null. The default model budget is $0.20, with provider charges accounted for separately. Check actual route settings and run ceilings in code. Older docs and saved runs differ.

Inspect these files first. Backend paths below are relative to `backend/src/researchassistant/`.

- `providers/model_choices.py`, `providers/llm.py`, `providers/v2_routing.py`, `providers/mimo.py`, `providers/v2_budget.py`. The OpenAI reasoning payload also passes through the provider adapter in `providers/mimo.py`.
- `platform_support/desktop_settings.py`, `api/provider_connections.py`, the `/api/model-options` route, profile migrations, generated API contracts, CLI overrides and price accounting.
- From repo root, inspect `frontend/features/preferences/model-selection.tsx`, `settings.ts`, `panel.tsx` and the preference hooks in that directory. Also inspect `docs/model-settings.md`, `tests/test_stage_model_choices.py`, `tests/test_model_cache_pricing.py`, `tests/test_v2_phase2_routing.py`, `tests/test_audit_provider_budget.py` and frontend regressions.

## V3 product direction

Keep one shared research pipeline for the original claim. Direct evidence gets **the entire existing multi-round process**, up to four search rounds initially. Search plans can use varied terminology and source types according to the claim. The Director decides whether further searching, reading, tracing a source or stopping is most valuable.

### What we dropped

- No permanent academic, government/institutional or alternative-terminology branches. They overlap and can duplicate work.
- No separate investigations for mechanisms, exceptions, limitations or primary sources by default. Mechanisms are useful when the claim concerns them. Record relevant caveats and contrary evidence encountered. Respect the user's enabled research directions.
- No multiple copies of V2 running side by side. No automatic increase in the round ceiling.
- **No dedicated cross-source analysis, contradiction-resolution or synthesis agent.** Keep duplicate detection, shared-study warnings, source independence checks and qualification of individual quotations.
- **No general results-page redesign** (former item 14). Minimal display changes needed for live findings, multiple quotations or reranked recommendations remain distinct from a visual overhaul. Settings is the requested design project.

### Revised flow

```mermaid
flowchart TD
    A["Exact claim and selected direction"] --> B["Research Director and Search Planner"]
    B --> C["Enabled search providers in parallel"]
    C --> D["Shared discovery, deduplication, ranking and Scout"]
    D --> E["Capture and preserve source text"]
    E --> F["Local passage retrieval"]
    F --> G["Multi-finding extraction"]
    G --> H["Analyst and exact quotation checks"]
    H --> I["Admitted findings and source history"]
    I --> J["Reassess remaining evidence gaps"]
    E -->|Access problem| K["Seek an authorized alternative"]
    K --> E
    J -->|Missing evidence| B
    J -->|Promising reference| L["Trace original source or citation"]
    L --> D
    J -->|Missing passage| F
    I --> M["Targeted verification and live findings"]
    J -->|Complete or budget reached| N["Rank assessed evidence and release"]
    M --> N
```

The diagram shows dependencies. Run ready work concurrently. Searches can continue while other sources are screened, captured, extracted, analyzed or checked. Each source waits only for its prerequisites and shared capacity. Reassess as new evidence arrives without calling a model after every event. Do not make every source wait for the slowest one. Final release reconciles settled outcomes, outstanding work and verification status.

One run owns all budgets, deduplication, scheduling, provider limits, checkpoints and evidence. V2 already has overlapping stages, early assessment, adaptive follow-ups, protected downstream budgets, bounded retries, capture recovery, gap-based prioritization and rolling analysis. Build on these. Current scheduling policies include Scout, Capture and Extraction at 4–6 workers each, Analysis at 5–8, six candidates per fresh Scout batch and ten shared model slots. These are limits, not a request to launch every worker at once.

## V3 feature backlog after discussion

The first four are the proposed core. The remaining features were retained for consideration. The estimates and implementation order need validation. No feature in this list was implemented during the conversation.

| # | Feature | Intended behavior |
|---|---|---|
| 1 | Adaptive Research Director | Extend current planning and gap decisions to select the most valuable next action. Prefer explicit rules where sufficient. Avoid an extra model call for every decision. |
| 2 | Deep document retrieval | Search captured text locally for the best exact passages, table context, results and limitations before extraction. |
| 3 | Multi-finding extraction | Allow several distinct, independently traceable findings per source in one extraction call where feasible. Do not fill a quota or split one result into redundant fragments. |
| 4 | Post-analysis ranking | Recommend reading based on assessed evidence quality, directness, relevance to the requested direction, limitations and independence. Preserve provisional selection history separately. |
| 5 | Citation investigation | Selectively follow relevant references and later citing papers using existing OpenAlex capabilities when configured. A citation alone does not indicate agreement. |
| 6 | Original-source tracing | Follow a reported statistic or quoted study to the primary publication, dataset or report. Use title and identifier searches for material outside citation databases. |
| 7 | Enhanced Exa discovery | Test short query-relevant highlights for ranking and Scout. Compare against metadata-only search. Highlights are untrusted discovery material and cannot become admitted quotations. |
| 8 | Improved capture | Preserve important PDF sections, tables, headers, units and footnotes before truncation. Keep bounded resource limits and explicit omission markers. |
| 9 | Targeted rereading | When extraction misses a specific measurement or qualifier, search a different window in the same document before paying for another web query. |
| 10 | Independent evidence verification | Check important findings against their passages for scope, direction, numerical interpretation and causal overreach. Preserve deterministic quotation checks. Evaluate a selective second model pass against its cost. |
| 11 | Intelligent budget allocation | Protect enough capacity to screen and analyze a useful result before opening a search. Replace low-value follow-ups with better actions within the user's total limits. |
| 12 | Live evidence results | Surface settled findings as they arrive. Distinguish promising leads, admitted evidence and independently checked findings. The current progress page already shows promising works. |
| 13 | Persistent investigations | Continue a focused question from prior research, trace a number, narrow a scope or explicitly refresh. Preserve previous releases. Reassess earlier leads for the current claim. |

### How the Director should work

| Situation | Useful action |
|---|---|
| Search returned generic coverage | Change terminology, comparison, source type or measurement |
| A promising publication is blocked | Look for a permitted accessible copy, publisher or repository |
| A page cites a decisive figure without explaining it | Retrieve the named original work |
| A captured document lacks relevant context in the first excerpt | Search the remaining captured text for the missing information |
| A key section was omitted at capture | Attempt authorized bounded recapture where worthwhile, otherwise disclose the omission |
| Good evidence is already available | Seek independent confirmation only where useful, or stop |
| Repeated attempts add nothing or the next action cannot fit | Stop with an explicit unresolved reason |

Bound every action, detect repeated searches and rereads, preserve cancellation and resume, and keep unknown paid outcomes reserved. Differentiate absent evidence, inaccessible evidence and work prevented by budget. Never treat a failed search as proof that research does not exist.

## Deep document retrieval and multi-finding extraction

This is primarily a **local software component between capture and extraction**. Scout screens potential sources. Retrieval finds useful passages inside a captured source. The Extractor selects exact quotation ranges. The Analyst evaluates the resulting evidence. No additional web service or LLM agent is required for routine retrieval.

### What V2 does now

- `providers/normalization.py` bounds PDF capture at 12,000 words, with a configured page limit up to 100. Larger PDFs can be rejected. Retained content can omit passages. Deep retrieval cannot recover text that never entered the snapshot.
- `evidence/source_excerpt.py` already uses weighted claim terms, nearby sentence windows, result and caveat cues and Probe passages. The current extraction view is capped at 8,000 UTF-8 bytes, not 8,000 tokens. `agents/v2_extraction.py` checks selected sentence IDs and exact offsets. `agents/v2_evidence_analyst.py` also receives bounded context.
- `research/source_preview.py` handles earlier preview selection. Keep preview, extraction and evidence admission separate.
- The current V2 Ledger enforces a unique run/source pair. Supporting multiple findings requires versioned persistence and contracts, plus changes to counting, checkpoints, validation, display, export and resume. A prompt edit alone cannot do it.

### Proposed implementation

1. Keep exact page and sentence references, snapshot hashes, character offsets and omission boundaries. Split long documents into overlapping, section-aware passages. Never reconstruct quote text from tokenized chunks.
2. Use SQLite FTS5 BM25 as the first local baseline. Search the claim, outcome terms, comparison, planned synonyms and missing measurement. Compare it against V2's existing excerpt selection. Short documents that already fit can skip indexing.
3. Test one shared, compact local embedding model for semantic matches. A possible English candidate is quantized ARM64 MiniLM through ONNX. Verify packaging, license, tokenization and Apple Silicon performance. Load it once per active research process, use small batches, discard temporary indexes and offer keyword-only fallback. No neural reranker is required initially.
4. Merge keyword and semantic results, avoid redundant windows and keep enough neighboring context for units, table headers, limitations and methods. Pass compact, exact, numbered passages to the existing Extractor. Do not quote across omitted PDF text. Withhold ambiguous table values.
5. Let the Extractor propose multiple distinct findings where justified. Each needs exact quotation spans, supported factual statement, relationship, claim fit, evidence quality, scope, limitations and a stable finding ID. Track independent studies separately from raw finding counts.
6. Permit a bounded second retrieval only for a specific unresolved issue. Cache selected windows and use a new action signature so an unchanged input cannot loop. Count any extra model work against the existing budget.

Example — for “Artificial turf costs less to maintain than natural grass,” independently extract comparable maintenance totals, labor or repair costs where directly relevant. Keep estimates distinct from actual spending. Annual and lifetime costs need separate labels. A claim about maintenance costs does not automatically justify a separate investigation of every component of maintenance.

## What we measured in the previous conversation

These are historical, read-only observations from the user's desktop database. They are not evaluations of a shipped V3. The data was in the active imported history database under `~/Library/Application Support/ResearchAssistant/imports/`, not the older checkout database. Verify the active path and run IDs if reproducing. Use read-only access. Do not expose secrets, copy private databases into Git or overwrite saved results.

### Search providers

The most recent completed run at the time was “Human oversight makes military AI safer” (ID prefix `f253aa05`). It used Exa and Serper only. Exa supplied 12 admitted findings and all three admitted recommendations. Serper supplied four admitted findings. The previous run, “Using AI in attacks increases civilian harm” (`81743832`), used all four plus arXiv. Serper had seven admissions, Brave four, Exa three and SerpSearch two. SerpSearch found the sole recommended and admitted source, an Airwars investigation.

Across the **21 completed runs that used all four** named providers, the recorded counts were as follows. A shared source is credited to each provider recorded by the app. Exclusive means the app credited that provider alone. Redirects, mirrors and metadata differences limit attribution.

| Metric | Exa | Brave | Serper | SerpSearch |
|---|---:|---:|---:|---:|
| Searches | 88 | 52 | 54 | 58 |
| Results retained | 2,149 | 401 | 393 | 336 |
| Admitted | 138 | 52 | 47 | 11 |
| Recommended and admitted | 62 | 14 | 14 | 6 |
| Exclusively credited recommendations admitted | 59 | 6 | 4 | 6 |
| Zero-result searches | 2 | 11 | 11 | 34 |

Exa led in admitted recommendations in 18 of 21 runs and contributed 62 of 85 overall. It generally had more searches and a 25-result depth versus ten for Brave and Serper. In a smaller matched-query check of 20 identical query texts within runs, Brave received credit for 36 admissions and Serper 22. SerpSearch recorded 21 malformed pages among 58 searches. Investigate the app's parsing, transport and outcomes before attributing every failure to the provider.

Working recommendation — Exa first, Brave as a complement, Serper for additional targeted coverage, SerpSearch optional pending reliability work. These are observations from uneven historical usage, not a universal ranking or a decision to remove any provider. Do not silently change my provider settings.

### Pipeline diagnosis

The broader sample adds the newest Exa/Serper run, giving **22 completed runs** across 12 turf, eight license-plate-reader and two AI claims. All had support-only search enabled. Topics repeated and budgets and ranking versions varied. The findings below are app ratings, not independent human judgments.

- 241 admitted findings. Of these, 42 had claim fit at least 4/5 and evidence quality at least 3/5. Seven runs had none meeting both criteria. Five findings had the separate Strong entailment label, 157 Partial and 79 Weak.
- 18 of 22 ended with a recorded material gap. Some gaps are legitimate. Do not force a positive conclusion.
- Across all 22 runs, all 2,299 recorded Exa results lacked both snippet and abstract. The inspected adapter is metadata-only. Test short highlights without treating them as evidence.
- All 27 recorded citation seed decisions skipped expansion. The reason combines missing provider capability and lack of a reliable seed. Distinguish these before assuming a code defect.
- The last search rounds of the two newest runs returned 35 and 10 results but had zero Scout reviews. Of those, 34 and 10 were marked budget-limited. Check differences between follow-up estimates and actual downstream reservations before changing caps.
- A later playing-time run received 12 prior-source suggestions, many about injuries and costs. A previously useful Montgomery County URL appeared at ranks 104 and 44 but missed Scout both times. Wayland's cost report also missed screening in a repeat search. Match saved leads by outcome and comparison, then verify afresh.
- The San Diego maintenance example in saved history was an estimate of $21,600 versus $49,375 per year. Other reports contained unlike time bases. These saved examples were not independently checked in the chat.

### Offline recommendation experiment

V2's Sources tab displays the pre-analysis recommendation order. Of 102 recommendations, 88 were admitted. Keep each run's first three positions, or fewer if it had fewer, giving 62 slots. From the same saved runs, compare alternative lists using admitted sources.

| Ordering | Admitted in 62 slots | Fit ≥4 and quality ≥3 | Weak entailment | Qualifying first pick |
|---|---:|---:|---:|---:|
| Recorded recommendations | 53 | 14 | 12 | 4/22 |
| Admitted first in original priority order | 62 | 14 | 17 | 5/22 |
| Quality first, then fit | 62 | 22 | 13 | 11/22 |
| Combined fit and quality | 62 | 28 | 3 | 14/22 |

For the combined rule, sort admitted sources by descending sum of fit and quality, then descending lower of the two scores, then descending quality. Break ties by existing recommendation and queue rank, missing ranks last, then stable source order. The threshold count improved in ten runs, tied in eleven and fell in one. The most recent seven runs alone went from three to six qualifying positions.

**14 to 28 is a ranking proxy only.** The same model ratings were used to choose and score the results. It shows an opportunity to surface good evidence already found. It does not demonstrate doubled research quality, new useful sources or more accurate claims. Production ranking should account for requested direction, directness, study identity and relevance, and keep promising unassessed leads clearly separate.

## Performance, cost and the user's Mac

The user is especially concerned that V3 could take three times as long. Keep end-to-end time, time to first useful finding, peak memory and all costs visible in evaluations. Concurrency can hide some latency but cannot erase extra computation or paid calls.

| Item | Measured or observed in this chat |
|---|---|
| Computer | Apple M5 MacBook Air, 10 CPU cores, 16 GB unified memory |
| Available disk at inspection | About 616 GiB |
| Installed app and application data | About 1.8 GB and 1.7 GB respectively |
| BM25 input | 21 readable captures, 46,587 words, 397 passages from the newest run |
| Test method | In-memory SQLite FTS5, Porter tokenizer, 150-word windows every 120 words, an OR query of claim words, top six passages per document |
| Indexing plus queries | About 15–17 ms across five trials |
| Index size and memory | 692,224 bytes of index pages and 27.4 MB peak for the entire standalone Python test process |

The benchmark excluded full app operation, document download, model inference and semantic embeddings. It measured speed, not retrieval relevance. The earlier rough planning estimate for local retrieval without a neural reranker was 115–380 MB extra RAM and 50–200 MB disk including runtime dependencies. The [quantized ARM64 MiniLM model file](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/tree/main/onnx) was listed at 23 MB. Model file size alone cannot predict peak memory. Semantic retrieval remains unbenchmarked.

Proposed standard-mode targets, not promises or confirmed hard settings:

- At least 2× independently judged useful evidence at matched spending and reading depth.
- No more than 25% additional elapsed time, under 500 MB additional peak RAM and under 250 MB additional installed size.
- No increase in default API spending. Local search has no per-query provider charge. Extra paid extraction, verification or search must be measured separately.
- Preserve exact quote integrity. Track unsupported interpretations and duplicate evidence. Earlier aspirational targets included halving unsupported conclusions and time to verify a useful comparison, and reducing duplicates presented as independent by 75%.

Fast, Standard, Deep and Exhaustive profiles were brainstormed with speculative runtime ranges. No depth modes, higher spending or runtime multipliers were agreed. Prioritize the standard workflow.

## Delivery sequence and acceptance

Suggested order for discussion, not a mandate to implement everything together:

1. Implement and verify the confirmed model catalog. Deliver the separate Settings controls with compatibility, transport and pricing tests. Keep model routing changes separable from V3 retrieval experiments.
2. Freeze a baseline. Replay the post-analysis ranking alternative and document retrieval alternatives on the same saved inputs. Measure keyword-only retrieval before adding an embedding runtime.
3. Implement better capture, precise local passage retrieval and bounded rereading. Evaluate whether highlights or semantic retrieval add enough independent value to ship.
4. Add versioned multi-finding extraction, evidence storage, validation, status and export support. Use post-analysis ranking for final recommendations. Ensure multiple quotes from one study do not crowd out other sources.
5. Extend the existing controller with action selection, budget protection, citation and primary-source tracing. Compare against ordinary V2 follow-up searches at equal spend.
6. Evaluate selective verification, early display of settled findings and persistent follow-ups. Keep the existing results design unless a specific feature requires a minimal change.

### How to test a genuine 2× improvement

Use the existing evaluation harness and `evaluations/cases/research_quality/PROTOCOL.md`. Preserve frozen cases and held-out topics. The previous pilot did not establish a current live quality baseline. Compare V2, ranking-only, identical-capture retrieval, and full V3. Keep directions, model routes, provider access, spending and time limits matched. Include failed runs and log unknown costs.

Blind reviewers should count distinct directly useful, correctly interpreted, quote-supported findings among the first five per claim. Credit valid counterevidence in the appropriate direction, avoid counting the same underlying study as independent confirmation, and assess appropriate abstention separately. Use new topics covering quantitative, causal, policy and sparse-evidence claims. Group related claims in the same split. A 30-claim pilot was suggested to estimate variance before a larger held-out check.

Report paired differences, ratio of means, uncertainty by topic family, actual cost, time to first useful evidence, end-to-end latency, storage and peak RAM. Check whether doubling is possible under the chosen ceiling before testing. A baseline above 2.5 useful findings in five positions cannot double on that scale. Freeze the metric before tuning and never present the offline ranking proxy as independent proof.

### Engineering references and guardrails

Read `.agent/AGENTS.md`, applicable nested instructions including `frontend/AGENTS.md`, `.agent/PLANS.md`, `docs/project/CONVENTIONS.md`, `ARCHITECTURE.md`, `DECISIONS.md`, `STATUS.md` in that directory and `tests/README.md`. For frontend code read the relevant installed Next.js documentation as directed by the repository. Check source and actual runtime settings when documents differ.

| Area | Starting points under the backend package unless otherwise indicated |
|---|---|
| Planning and follow-up | `research/v2_orchestrator.py`, `agents/v2_initial_planner.py`, `agents/v2_gap_analysis.py`, `agents/adaptive_planning.py`, `agents/adaptive_execution.py`, `agents/followup_context.py`, `agents/post_analysis_round.py` |
| Provider discovery and budgets | `providers/exa.py`, `research/metadata_ranking.py`, `research/discovery_policy.py`, `research/seed_expansion.py`, `providers/openalex_neighborhood.py`, `agents/v2_discovery.py`, `providers/run_scheduler.py`, `providers/v2_budget.py` |
| Capture and analysis | `agents/capture_overlap.py`, `agents/evidence_checkpoint.py`, `agents/v2_source_selection.py`, `agents/v2_deep_analysis.py`, `agents/v2_evidence_admission.py` and the retrieval files above |
| Evidence and reading order | `contracts/model_evidence.py`, `agents/v2_final_output.py`, `evidence/brief_export.py`, `evidence/report_presentation.py`, `storage/saved_source_suggestions.py`, repo-root `frontend/features/results/sources-tab.tsx` |

Keep immutable snapshots, same-run provenance, sentence offsets, quotation hashes, exact validation, credential isolation, durable spend accounting, bounded retries, cancellation and restart compatibility. Do not repeat calls with unknown outcomes or spend their reservations twice. Preserve V2 history and exports. Use new policy identities for changed execution and leave old prompts intact. Use mock providers and offline replay by default. Previous paid-test approval is exhausted. Do not use private run data in external queries.


## Online research carried forward

These references inspired the design. Product descriptions illustrate features. Published results belong to their original experiments. The superseded features mentioned by other products are not automatically part of our scope.

| Reference | Useful idea | Evaluation question |
|---|---|---|
| [ChatGPT deep research](https://help.openai.com/en/articles/10500283-deep-research-in-chatgpt) and [Consensus High effort](https://help.consensus.app/en/articles/11740827-how-to-use-high-effort-in-consensus) | Steer a focused follow-up without launching permanent parallel branches | Can a user correct a mistaken interpretation without repeating unrelated work? |
| [Elicit screening](https://support.elicit.com/en/articles/14759154-systematic-reviews-in-elicit), [Elicit columns](https://support.elicit.com/en/articles/14758162-create-and-save-columns-in-elicit) and [NotebookLM tables](https://blog.google/innovation-and-ai/models-and-research/google-labs/notebooklm-data-tables/) | Criteria with supporting passages and structured fields per finding | Can someone verify a reported number and its scope in under a minute? |
| [ResearchRabbit](https://learn.researchrabbit.ai/en/articles/12454547-how-to-explore-a-paper-s-citations-later-work-in-researchrabbit) and [PaperQA2](https://www.futurehouse.org/research/engineering-blog-journey-to-superhuman-performance-on-scientific-tasks) | Citation navigation from useful papers and passage reranking | Compare original studies retrieved per fixed budget against another keyword query. PaperQA2 observed better recall with little change in precision. |
| [Exa Search](https://exa.ai/docs/reference/search) and [Anthropic contextual retrieval](https://www.anthropic.com/research/contextual-retrieval) | Short highlights for screening and reranking passages in captured documents | Anthropic measured top-20 retrieval failures of 5.7% versus 1.9% in its own experiment. Test highlights and passage ranking separately. PaperQA2 found smaller gains from changing embedding approaches once reranking was active. |
| [OpenScholar](https://www.nature.com/articles/s41586-025-10072-4) and [FIRE](https://aclanthology.org/2025.findings-naacl.158/) | Reopen retrieval when verification reveals missing evidence | Can targeted rereading fix an unsupported interpretation? |
| [Anthropic Research](https://www.anthropic.com/research/multi-agent-research-system) and [Google Research](https://research.google/blog/towards-a-science-of-scaling-agent-systems-when-and-why-agent-systems-work/) | Parallelize independent investigations and centralize dependent judgments | Compare with a single planner under equal spend. Coordination can hurt sequential reasoning and raise token use. |
| [Cochrane data collection](https://www.cochrane.org/authors/handbooks-and-manuals/handbook/current/chapter-05) and [synthesis](https://www.cochrane.org/authors/handbooks-and-manuals/handbook/current/chapter-12) | Identify shared studies and avoid treating duplicates as independent evidence | Seed duplicate publications, different units and overlapping cohorts into regression cases. |
| [Crossref Retraction Watch](https://www.crossref.org/documentation/retrieve-metadata/retraction-watch/) | Link updates to exact identifiers and record when checked | Distinguish corrections, retractions, unresolved identifiers and missing coverage. A missing notice cannot certify validity. |
| [ALCE](https://aclanthology.org/2023.emnlp-main.398/), [SciFact-Open](https://aclanthology.org/2022.findings-emnlp.347/) and [DeepResearch Bench](https://arxiv.org/abs/2506.11763) | Score retrieval, citation support, completeness and report quality separately | Use human judgments on the actual report. Keep paper-level and sentence-level denominators distinct. |
