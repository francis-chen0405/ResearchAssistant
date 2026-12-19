# ResearchAssistant V3 • Decision record for the prompt-writing chat

**December 12, 2026 · Francis · ResearchAssistant · Planning only**

## 1. What the next chat is for

Francis wants the next chat to create the complete sequence of implementation prompts for V3. This document records the product decisions and the engineering work those prompts must cover. It contains no implementation prompts or authorization to execute them. The intended product is a local desktop research assistant that finds better sources and exact, usable quotations for the precise claim and direction the user selects. The change should be substantial enough to rival V2 introducing multi-round research.

**Decision status.** Product scope and performance targets below reflect the discussion through December 12. Technical recommendations, suggested tests, the proposed delivery order and the remaining decisions in §18 are explicitly distinguished from those approvals. Later instructions from Francis control. In conversation, take one decision at a time, be concise, explain costs and seconds, and avoid repeatedly requesting generic confirmation.

**Precedence.** This document supersedes the scope in [the earlier V3 handoff](ResearchAssistant-V3-Handoff.md) and [original proposal](researchassistant-v3.md). Those files remain useful historical context. A reference to an old design does not bring back a cancelled feature. The checkout inspected for this record was on master at 6741019. Verify the live tree and instructions again. Preserve existing tracked and untracked work. The earlier two proposals were untracked. No runtime changes, implementation, real research submissions, credential changes, release, installation, commit or push are part of this planning task.

### Scope at a glance

| ID | Decision | Essential outcome |
|---|---|---|
| 1 | Adaptive Research Director | Replace Gap Analysis for fresh runs. Rules do routine work. One asynchronous AI decision at a time, up to six rounds. |
| 2 | Deep document retrieval | Local BM25 plus BGE-small-en-v1.5, then exact context selection. |
| 3 | Multi-finding extraction | Up to 3, 5 or 8 distinct findings per source, up to three linked quotations each. |
| 4 | Post-analysis source ranking | Five scored axes, weighted top three findings, top five sources in each enabled direction. |
| 5 | Citation investigation | Local references plus independent citation-provider settings, backward and forward citations, related works lower priority. |
| 6 | Original-source tracing | Direct pointers and limited reliable bibliographic resolution. No dedicated web hunt. |
| 7 | Enhanced search discovery | Exa highlights, Brave extra snippets, other available snippets and abstracts. Improve local ranking and Scout. |
| 8 | Improved document capture | Selective PDFs, structured tables and HTML. No OCR. |
| 9 | **Removed** | No targeted rereading action, queue, quota, control, benchmark arm or extra model pass. |
| 10 | Deterministic verification only | Exact quotation, provenance, number, location, attribution and duplicate checks. No AI verifier. |
| 11 | Intelligent budget allocation | Historical forecasts and progressive authorization, enforceable limits before each request. No fixed percentage pots. |
| 12 | Live evidence results | Update Sources So Far. Analyzed and Promising only. Highlight recommendations inline. |
| 13 | **Removed** | No continuing completed investigations, refining, source investigations or refresh workflow. |
| 14 | Model and Settings redesign | Seven stage rows, separate model and reasoning, plus independently configurable citation providers. |

The original proposal also used “14” for a general results redesign. That redesign was dropped. In this file 14 means Settings only. Results and export changes must serve specific evidence, ranking or provenance requirements. Keep existing history, interrupted-run Resume and Retry, and current prior-source suggestions. No automatic cross-run evidence reuse.

**Other exclusions.** No parallel copies of V2, permanent academic/government/terminology branches, dedicated cross-source synthesis or contradiction agent, separate mechanism investigations by default, new depth modes, mandatory paid subscriptions, automatic budget increases or stronger model substitutions. No new AI agent for retrieval, scheduling, reference parsing, scoring arithmetic, verification, or context summarization.

### Approved targets and interpretation

| Target | Meaning |
|---|---|
| 2× research quality | More independently judged, distinct, directly useful findings supported by exact quotes at matched spend and reading depth. §17 proposes the test. |
| At most 25% longer | Compare end-to-end elapsed time on matched workloads. The historical 591.05 s median implies about 739 s, or 12 min 19 s, if used as the baseline. The conversational 12.5 minutes rounded V2 to ten minutes. |
| Under 500 MB added peak RAM | Compare the complete app process tree with the same workload on the same Mac. Include temporary parser and embedding peaks. |
| Under 250 MB added installed size | Include required model weights, tokenizer, ONNX runtime, PDF libraries and packaging overhead. Report temporary indexes and run-data growth separately. |
| $0.20 default model cap | Keep the cap. Discovery and acquisition provider budgets are separate. No new mandatory subscription. |
| Six search rounds maximum | Includes Round 1. Never a quota. Additional rounds remain conditional on usefulness, permission, cost and capacity. |

These are goals for the completed implementation. No V3 speed, quality, RAM or cost improvement has been demonstrated. Francis chose to implement both retrieval methods up front and benchmark alternatives **after all features are implemented**. Preserve baseline inputs before changes. Correctness tests still belong with each change.

## 2. Shared pipeline and proposed engineering boundaries

**Agreed behavior.** One original claim, one shared run, one evidence pool, one owner of spend and scheduling. Preserve the exact claim string and enabled directions throughout. A search direction describes what was sought. An assessed relationship describes what the text actually establishes. Preserve contrary evidence encountered, uncertainty, scope and limitations without launching a disabled direction.

1. Initial Planner identifies claim components, desired evidence and terminology. Search planning converts objectives to bounded queries and enabled lanes. The application owns executable syntax and permissions.
2. Providers search in parallel within their limits. Normalize, deduplicate, rank metadata, then send eligible batches to Scout.
3. Capture authorized readable material. Recover known alternatives when appropriate. Retain immutable snapshots and omissions. Preserve the existing early assessment and selection paths.
4. Use local retrieval to choose exact numbered passages. The Extractor proposes distinct findings. The Analyst assesses each finding. Deterministic validation admits only intact, eligible evidence.
5. Recompute source rankings as admitted findings settle. Update progress and final output from the same ranking policy. Feed observations, gaps, failures and budgets into the Director.
6. Authorized citation and tracing discoveries rejoin the same queues. The Director can request a new round while independent work continues. At the end, reconcile outstanding tasks, release eligibility, unresolved gaps, counts, spending and export integrity.

**Recommended architecture to confirm.** Extend the existing orchestrator, worker scheduler, provider adapters, accounting journal and evidence owners. Add versioned V3 behavior for fresh runs. Keep older bytes, identifiers, policy meanings, validators, read paths and exports. Avoid a second implementation of the entire pipeline. Stage decisions consume frozen typed inputs and publish durable outcomes. Resume reuses exact completed work and refuses incompatible execution identities. The current code already uses some internal policy names containing “v3”. Give new policies unambiguous identities.

### Current V2 details that change the implementation plan

- Electron serves a static Next.js renderer and launches a local Python API. Python owns credentials, network access, SQLite, research, models and extraction. Preserve this boundary.
- V2's initial Planner already emits Round 1 searches. The approved logical flow is Planner → Search Agent responsibilities → execution. Reuse existing first-round query generation if equivalent. An extra paid Round 1 planning call was never requested.
- Current early assessment can supply up to four sources before the first Gap Analysis. A hard wait for five before unlocking the rest of the pipeline can deadlock. Treat five as a trigger, allow depletion/transition decisions with fewer and keep eligible work moving.
- V2 has special Round 3 and Round 4 paths. More rounds touch prompt text, validators, persisted schemas, round-aware IDs/keys, UI, accounting, replay, aggregates and exports. Audit all occurrences of four-round assumptions including final source selection limits. Preserve existing total caps unless specifically changed. Do not duplicate the fourth-round implementation twice.
- Existing fresh concurrency limits are Scout, Capture, Extraction 4–6 each, Analysis 5–8, ten shared model slots, up to six candidates per fresh Scout batch, six capture transports and one browser. Preserve demand-based expansion, overload cooldown, downstream backpressure, protected early slots, fair rotation and rolling refill. These are ceilings. Avoid simultaneous CPU-heavy embedding sessions per worker.
- Current acquisition and ranking already include conditional recovery, exact-body/mirror handling, claim-focused excerpts and analyzed feedback. Current model selection skips the selector when all survivors fit. Preserve these working paths. Do not require a selection-model recommendation for post-analysis ranking.
- Writable schema 18 includes a unique run/source admission constraint and V2 round bounds. Version multi-finding persistence explicitly. One row per source cannot represent V3 by changing the prompt alone. Maintain read-only historical schema support, backups and atomic migrations.

## 3. Feature 1 • Adaptive Research Director

### Responsibility split

| Local application rules | AI Director |
|---|---|
| Track counters, provenance, deduplication, action eligibility, priorities, capacity, costs, cancellation and hard stops | Evaluate sufficiency, identify material gaps and their importance, assess likely research gains |
| Execute initial passage retrieval, permitted recoveries, clearly attributed traces, citation screening and other approved tasks | Select strategy, prioritize gaps, direct follow-ups and decide whether ambiguous eligible research opportunities merit more work |
| Compile validated actions, reject duplicates, apply provider controls, reserve actual transport exposure and freeze checkpoints | Supply concrete missing measurements, comparisons, scope and terminology to the separate Search Agent |
| Detect diminishing returns, no actionable leads and hard limits | Explain early stopping when stronger evidence is unlikely or remaining uncertainty is minor or inaccessible |

The Research Director takes over Gap Analysis's fresh responsibilities and model selector. Keep the old stage decodable. No second strategy model running alongside Gap Analysis. Keep Search Agent separately configurable. It chooses queries, phrasing and eligible providers within the Director's objectives. Rules enforce provider settings, syntax, novelty and budgets. Search rounds 2–6 need Director authorization. The Director can adjust action priority with a recorded reason, never bypass permissions or limits.

### Activation and memory

- Start a routine strategic review after five **analyzed sources**. Consider another after eight additional analyzed sources only if material information changed. Eight findings from one document are one analyzed source.
- Also consider an assessment when fewer than three promising sources remain and more research may help, when rules cannot resolve a strategic choice, or before a round transition lacking a valid decision.
- Use at least 20 seconds between routine calls. Coalesce concurrent triggers. One running call and at most one pending reassessment flag per run. Update local state throughout. When the call settles, recheck the flag against the newest evidence and avoid unnecessary calls. A model still running when twenty sources finish must never leave twenty requests queued.
- Prioritize eligible Director calls with Planner at the next shared model slot. Never preempt an in-flight call. Skip stale, redundant or unaffordable calls. Other tasks wait only for prerequisites, capacity and budget. Keep decisions and outstanding work distinguishable. Reject stale dispatch when a gap has already been filled, a search already started or eligibility changed.
- **Local run record** holds original claim, directions, plans, queries, attempts, source histories, assessed findings, limitations, unresolved gaps, prior actions and outcomes, spend, reservations and pending work. This is run-local state with restart checkpoints.
- **AI context** targets 4,000–8,000 total input tokens per activation, expanding only when necessary and affordable. Build automatically from the claim, directions, strongest and new findings, unresolved evidence requirements, high-value leads, failed attempts, prior decisions and resources. Distinguish assessed facts from leads. Preserve stable source, gap and finding IDs, omitted counts and uncertainty. Never send the entire database or use another AI call to summarize.

### Action priority

Normalize each factor to a comparable scale. Higher cost-efficiency scores mean cheaper and faster. Apply hard eligibility first.

| Factor | Weight |
|---|---:|
| Relevance to exact claim | 30% |
| Importance of evidence gap | 25% |
| Likelihood of useful evidence | 20% |
| Source quality and credibility indicators | 15% |
| Cost and time efficiency | 10% |

Use existing recorded data and model assessments. No extra scoring request. Permit independent high-value actions simultaneously. Record tie-breaks, progress and reason codes. Missing data should remain distinguishable from adverse data.

### Limits, exceptional decisions and stopping

| Action | Automatic authorization |
|---|---|
| Recovery | Up to two alternative locations per source after the first capture attempt. Use known permitted locations, repositories or provider metadata. |
| Trace | Up to two clearly linked original sources per document. Apply the stricter Feature 6 rules. |
| Citation exploration | Three candidates per qualifying source, six automatic source investigations per run, up to 100 references screened locally per source. |
| Depth | One generation automatically. Any extension requires an explicit Director decision with remaining capacity. |
| New broad or targeted web search | Requires Director authorization after initial planning. A web fallback must go through normal approved search planning. |
| Targeted rereading | Removed entirely. A bounded invalid-output retry on the same input remains distinct. |

Respect run-wide hard limits even for extra Director-authorized attempts. A→B is one generation. A→B→A never earns more quota. Track resolved work identities and all origins. Recovery, citation lookup and direct trace operations do not themselves advance the round counter. A newly authorized ordinary web-search round does.

Stop opening new work when no affordable productive path remains, when no actionable leads remain, or after two consecutive settled search rounds without meaningful improvement. After Round 6 stop new rounds. Finish eligible work already in progress within limits, except where cancellation or unknown outcomes require stricter handling. A failed provider, missing parse or blocked document never establishes that evidence does not exist. Distinguish strategic completion from budget, capacity, access, provider failure, unresolved unknowns and cancellation.

Francis prefers pursuing **stronger evidence until further improvement is unlikely**. Finding sufficient evidence alone should not end a promising search. Proposed progress signal for review — count a distinct useful result, a material gap narrowed, a significant improvement in best evidence, or substantiated qualification. Raw hit count, duplicates and unprocessed leads alone cannot reset the counter. Settle late evidence before declaring a round unproductive.

**Cost and time.** Local scheduling and context assembly add no API fee. A comparable V2 Gap call had median $0.00442 and 37.8 s. Use 30–50 s only as a rough per-call reference. A replacement call is not all incremental cost. An additional Search Agent call historically took 28.9 s and cost $0.00222 at the median, plus provider and downstream costs. Recovery can cost two lookups and captures per source, subject to configured provider charges. V2 readable capture median was 3.9 s. Parallel work may hide some latency.

## 4. Feature 2 • Deep document retrieval

Retrieval is local software between capture and extraction. Scout screens potential sources. The local index finds passages. The Extractor chooses exact quotations. The Analyst interprets evidence. No hosted embedding API, new AI stage or separate user installation.

**Configuration.** Ship keyword search and semantic search together. Use SQLite FTS5 BM25 and [BAAI BGE-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5) with ONNX Runtime. Prefer a tested quantized build for Apple Silicon. Load once per active research process, use bounded small batches, reuse within-run embeddings, discard temporary indexes after work and expose a semantic disable option. Fall back to keyword-only retrieval when unavailable, with diagnostics. Pin weights, tokenizer, pooling, normalization, query formatting, versions, checksums and license. Verify the specific exported artifact and native packaging on each supported platform. Avoid bundling a training stack. An earlier ~34 MB estimate was weights only. Budget the entire runtime.

**Passages.** Target 200 words with 50-word overlap. Respect sections, paragraph boundaries, sentence IDs, table headers, units and footnotes. Long sentences and tables require byte/token guards. Use an index-to-snapshot mapping for every candidate. Do not stitch omitted sections together. Expand near selected passages for interpretation when justified. Merge overlapping or redundant windows. Short documents can use the full retained text when it fits. Never create quotation text by decoding embeddings or a tokenized index.

**Search inputs.** Use the exact claim, available related terminology and synonyms, specific outcomes/measurements/comparisons, and outstanding evidence gaps. Reuse Planner and Director outputs. Do not manufacture a missing dimension or add a query-generation call. Merge candidate windows from those inputs and score locally.

| Passage signal | Weight |
|---|---:|
| Semantic similarity | 30% |
| Keyword relevance | 25% |
| Relevance to gaps | 20% |
| Evidence indicators, statistics, findings and comparisons | 15% |
| Section importance appropriate to the question | 10% |

Preserve caveats and methodology. No bonus simply for agreement. Proposed implementation detail — normalize BM25 direction and cosine values before combining. Renormalize across available signal families when semantic search is disabled or no gap exists. Record fallback, ranking version and stable ties. Score relevance independently from eventual evidentiary quality.

| Source | Initial passages sent to Extractor |
|---|---:|
| Low relevance but eligible | 1–2 |
| Normal | 3–5 |
| Highly relevant | 6–8 |
| Exceptional, complex, directly relevant | 9–12 |

Use fewer when useful content runs out. These are adaptive ranges within hard model, context and budget limits. No filling a quota. Define relevance bands from pre-extraction signals, never from an Analyst result that does not exist yet. V2 uses 8,000 **UTF-8 bytes** for its extraction view. Audit all relevant byte, token, sentence, prompt, Analyst and transport limits so V3 ranges can actually fit. Give explicit omission diagnostics where they cannot.

**Cost and time.** No local search API charge. Rough planning estimate 0.2–3 s per ordinary source including embeddings, potentially longer on 100,000-word documents. BGE performance is unmeasured. At Luna standard uncached input pricing and about 1.33 tokens per English word, 3–5 passages cost about $0.00008–0.00013 per source in input alone before context, instructions, output and cache effects. One 200-word passage is roughly $0.000027. The initial local BM25 experiment used 21 captures, 46,587 words, 397 windows, 150 words with stride 120 and six hits per source. It took about 15–17 ms total, ~692 KB of index pages and 27.4 MB peak for the standalone process. That experiment used different settings and measured neither BGE nor quality.

## 5. Feature 3 • Multiple findings from one source

**Unit of evidence.** A finding contributes a distinct relevant fact, measurement, conclusion or comparison. Several quotations repeating one result belong together. Distinguish projections from observed spending, annual from lifetime amounts, measured effects from mechanisms and association from causation. The original claim controls relevance. Do not turn every component into its own investigation.

| Source | Maximum distinct findings |
|---|---:|
| Normal eligible source | 3 |
| Highly relevant | 5 |
| Exceptional | 8 |

Use one extraction call per source where feasible. Zero is valid. Within a finding allow **one required primary**, **one optional supporting** and **one optional contextual** quotation. The primary establishes the proposition. The others supply additional facts and important scope, methods or limitations. Different sections of the same document can contribute separate exact passages. Each segment requires its own snapshot binding, order, offsets, original page/section when available and text verification. Never imply nonadjacent text was continuous.

**Example.** A comparative maintenance study may provide annual expenditure, labor hours and repair costs as separate findings if each materially informs the claim. An executive summary repeating total spending supplies a supporting quote. A caveat that one figure is a projection qualifies that result. Three findings still represent one source and potentially one underlying study.

**Adaptive analysis.** Remove duplicates before analysis. For 1–4 findings make one Analyst call. For 5–8 use two balanced groups of at most four, in parallel when allowed. Reuse one compact source and methodology assessment across groups where feasible. Avoid a third paid preprocessing pass. Give primary quotations and sufficient interpretive context first. Include additional quotations when they provide needed evidence. Never remove a material caveat just to save tokens. Return concise structured assessments per finding. One rejected result should not invalidate unrelated valid neighbors.

**Partial failure rules.**

- Drop an invalid optional quote. If its loss prevents safe interpretation, qualify or withhold the affected proposition.
- Reject a finding with an invalid primary quote. Preserve unaffected siblings and IDs immediately. No blanket second call to improve a mixed valid result.
- If the whole extraction fails with eligible invalid output, permit **one** measured retry on the original selected input. Freeze the failure and attempt. Stop on repeated failure. Never repeat unknown transport outcomes, non-retryable failures, or already completed items.
- Missing substantive information remains an explicit gap. The previously discussed reread path was cancelled. Reusing the original input for a validation repair cannot become a different passage-selection pass.

**Proposed data design.** Give every new finding a stable run-scoped ID. Track source, underlying study where confidently known, snapshot ID/hash, direction provenance, assessed relationship, supported proposition, quotation roles and ranges, limitations, five axes, admission state and failure reasons. Make each source's batch partitions, attempt IDs and durable settlement explicit. Enforce unique ownership at the correct granularity. A saved attempt, a quotation, a finding, a source, a publication and an independent study have different counts. Resume after one of two groups completes must neither call it again nor publish two copies. Keep V2's original records and round bounds intact. Migrate only in writable startup with verified backup and transactional tests. Include progress, inspection, export, result labels, continuation decisions inside a run and validation of partial sources.

**Cost and time.** Tentative extra $0.0003–0.002 and 2–12 s per multi-finding source over V2 with Luna. Longer output, a second Analyst request or retry may exceed that range. Single-call historical medians were $0.000716 and 6.4 s for extraction, $0.000994 and 12.1 s for analysis. Deduplication and quote validation are local.

## 6. Feature 4 • Rank sources after analysis

Keep the provisional Source Selection trail separate from final reading recommendations. Rank **sources**, with findings nested underneath. Only admitted findings contribute. Record credible author, publisher, study design, funding or other quality considerations in evidence quality. Do not add a separate credibility weight.

| Axis, each 1–5 | Weight | Meaning |
|---|---:|---|
| Entailment | 40% | How much of the exact claim the evidence establishes or challenges in the assessed direction |
| Evidence quality | 20% | Reliability of the source and method for the inference |
| Relevance | 25% | Match to the topic, comparison, population, outcome and scope |
| Directness | 10% | Whether the evidence addresses the claim explicitly or through proxies |
| Quotation usefulness | 5% | How clearly the quotation conveys the relevant evidence with necessary context |

**Entailment rubric.** 5 fully establishes the claim within its stated scope. 4 strongly establishes it with minor qualifications. 3 establishes a substantial portion. 2 establishes a limited component. 1 supplies minimal inferential support. Mirror the strength scale for challenging evidence. A high challenge score does not support the claim. Lack of evidence alone is not evidence against the claim. Valid uncertainty and unrelated findings remain subject to the existing admission rules. Do not convert historical Weak, Partial or Strong labels into invented numeric scores.

**Arithmetic.** Finding score = 0.40 × entailment + 0.20 × quality + 0.25 × relevance + 0.10 × directness + 0.05 × usefulness. Sort eligible findings within each source and direction by unrounded score. Take the best three with weights 60%, 25%, 15%. Divide the weighted sum by the sum of the weights actually present. One finding retains its own score. Two use 60/85 and 25/85. Additional findings remain available with no ranking effect. Do not round before sorting. Use a documented deterministic tie-break.

| Test case | Expected score |
|---|---:|
| Axes in table order 5, 4, 5, 4, 3 | 4.60 |
| One finding scoring 4.6 | 4.60 |
| Two findings scoring 5 and 4 | 4.705882… |
| Findings scoring 5, 4, 3 and 2 | 4.45 |

Show the best five eligible sources per direction as recommended. Fewer are fine. Keep all remaining admitted sources in order. With both directions enabled, compute separate supporting and challenging rankings. Keep actual relationships visible even when encountered outside the selected search direction. Do not let an opposite-direction finding inflate a source's score for this direction. Keep neutral or unresolved context outside those recommendation slots. Recency, quantity and publisher prestige alone confer no automatic bonus.

**No deduction for shared evidence.** Flag shared studies transparently. Preserve distinct reporting and uncertainty. Exclude verified exact duplicates from repeated presentation using the existing strict identity and snapshot rules. Do not collapse near-duplicates merely because titles, numbers or studies are similar. Keep each record's exact provenance. Never count multiple copies as independent evidence. No fixed diversity or shared-study penalty.

**Cost and time.** Local arithmetic, no additional API fee. Planning target under 0.1 s per ranking pass on ordinary runs. Any added scoring output belongs to the Analyst budget.

## 7. Feature 5 • Citation investigation

**Purpose.** Discover other relevant research from a valuable source. Look backward at works it references, forward at work citing it and, at lower priority, related publications. A citation indicates a relationship only. It does not establish agreement, criticism or reliability.

### Authorization and limits

Any one qualifying condition can nominate a source. Require an actionable lead or usable provider identity before dispatch.

1. Evidence quality ≥4 **and** relevance ≥4.
2. Entailment ≥4 with identifiable references.
3. A highly relevant passage directly attributes evidence to another study.
4. References plausibly resolve an outstanding material gap.
5. Explicit Director request within current permissions and budgets.

Limit automatic investigations to six source documents per run. Screen at most 100 references locally per source. Pursue up to three candidates total per source across all citation directions. One generation automatically. Escalation requires explicit bounded Director authorization. Global limits can allow fewer. Keep inspected references, provider results, unique pursued candidates and charged physical requests as separate quantities. Local processing of an already captured reference list is not permission to download 100 papers.

| Candidate ranking signal | Weight |
|---|---:|
| Relevance to original claim | 35% |
| Importance to cited passage | 25% |
| Potential to resolve gaps | 20% |
| Credibility and research quality indicators | 15% |
| Novelty relative to existing evidence | 5% |

Use metadata and local embeddings without additional AI calls. Keep missing metadata neutral. Never infer paper quality just from citation count. Preserve citation direction, origin, link context and identifiers. Normalize duplicate identifiers before the pursuit cap. Reconcile a target discovered by both citation and trace paths into one acquisition with both provenance links.

### Local and online methods

Keep citation providers configurable independently of normal search providers. A user may search via Exa and Serper and still opt into OpenAlex for citations. Respect disabled providers, keys, permissions, terms, shared quotas and rate limits. Do not silently enable services, query every provider for every paper or invent a universal price.

| Method | Role and limitation |
|---|---|
| Local parser and BGE | Link inline markers, URLs, DOIs and footnotes to bibliography entries and nearby relevant text. Keep the link from a specific source passage to the candidate. Maintain a run-local relationship map. |
| [Crossref](https://www.crossref.org/documentation/retrieve-metadata/rest-api/) | Validate DOI identity and resolve reliable bibliographic details. Extend existing exact DOI support carefully. Metadata does not supply admitted quotations. |
| [OpenAlex](https://help.openalex.org/how-to/api-recipes/) | General reference, citing and related work discovery when enabled. Reuse the existing adapter and verify exact IDs. |
| [Semantic Scholar](https://api.semanticscholar.org/api-docs/) | Optional citation contexts, intent and related publications where permitted. Review [data-use and API terms](https://api.semanticscholar.org/license/) and rate limits before integration. |
| [OpenCitations](https://api.opencitations.net/index/v2) | Optional alternative incoming/outgoing citation links using supported identifiers. Respect current access-token guidance. |
| [PubMed/PMC](https://pmc.ncbi.nlm.nih.gov/tools/cites-citedby/) | Scientific and biomedical links using available article identifiers. A normal PubMed text search and a citation lookup have different capabilities. |
| Existing web providers | Last resort for unresolved **citation investigation** references under ordinary Director-authorized search, especially reports or nonacademic material. Feature 6 has a narrower scope. |

Do not include Scite or a heavy standalone citation server in the initial plan. Follow configured services selectively and reuse known responses. If credentials or terms prevent use, disclose unavailability and proceed with eligible methods. No new subscriptions. No public redistribution of restricted provider records.

Feed candidates directly into shared deduplication, Scout, capture, selection, extraction, Analyst and deterministic admission. No new queue that bypasses evidence gates. Link every discovery to its parent and relation. New candidates may enter immediately, without waiting for a new web round. Persist a reason for skipping expansion, distinguishing disabled capability, missing identity, no relevant reference, duplicate, depth, quota, budget, provider failure and interrupted dispatch.

**Cost and time.** Local parsing and ranking incur $0 API charges. Roughly 1–5 s for an ordinary investigation lookup, before rate limiting or downstream processing. Authentication, quota and charges depend on each configured service. Reuse one shared provider balance across search and citation calls. At most 6 × 3 = 18 automatic pursuits before duplicates or tighter limits. Eighteen successful Luna extraction and analysis pairs alone would be about $0.031 at historical medians, excluding Scout, lookup, capture, extra groups and failures. They are part of the existing cap.

## 8. Feature 6 • Original-source tracing

Find the origin of a specific statistic, quotation, named study, dataset or attributed result. Reuse the Extractor's current call to identify explicit pointers. The local parser can identify additional direct links. Automatically pursue up to two promising originals per document, one generation, under the shared limits.

**Final scope after correction.** Follow direct hyperlinks, footnotes and DOIs. Retain an optional academic metadata fallback for an exact publication title or reliable identifier. Require confidence in the match and corroboration before binding identity. Skip ambiguous title matches. Do not create a dedicated web search, a hunt through saved captures or an AI investigation of ambiguous clues. Ordinary deduplication still prevents repeating work already identified.

Process the original normally and keep the reporting source. Prefer an equivalent original quotation where justified. Flag material discrepancies in value, unit, scope or attribution. A discrepancy is a prompt for caution, not a new cross-source analysis agent. Preserve both sources without score penalties or silently substituting quotes. Record “unresolved” when the publication cannot be verified.

**Cost and time.** Local identification costs $0. Estimated 0.1–3 s for a straightforward resolution before ordinary capture and analysis. Metadata service limits apply. The model cost of a newly processed original belongs to the standard pipeline.

## 9. Feature 7 • Enhanced search discovery

Use incoming text both **before Scout** for local BM25/BGE ranking and **during Scout** for the existing AI screening call. Retain fair provider opportunities, query provenance, title, identity conflicts and source type. A missing excerpt does not cause a penalty or disqualification.

| Provider | V3 behavior |
|---|---|
| [Exa Search](https://exa.ai/docs/reference/search) | Request query-relevant highlights, target 500 characters per result. Enforce a local bound because provider targets need not be exact. Preserve metadata-only fallback. |
| [Brave](https://api-dashboard.search.brave.com/app/documentation/web-search/query) | Enable or consume available extra snippets, up to five additional excerpts where supported. Select useful nonredundant text locally. Retain the ordinary description when unsupported. |
| [Serper](https://serper.dev/) | Preserve ordinary organic snippets. |
| [SerpSearch](https://serpsearch.com/docs) | Preserve visible organic result descriptions, distinguish missing descriptions from malformed or empty results. |
| Other enabled providers | Use available abstracts and snippets under existing field and input limits. Keep abstracts distinct from snippets. |

Keep excerpts clearly marked as untrusted discovery context. They cannot enter the Ledger or become quotations. Sanitize formatting, prevent injected instructions from altering tasks, and do not let repeated excerpts inflate semantic votes. Preserve provider defaults and independent settings. V2 already passes snippets and abstracts to Scout with bounds. Extend those paths. Do not add a per-result contents fetch by default.

**Cost and time.** [Exa search pricing](https://exa.ai/pricing) distinguishes search content from separate contents and summary requests. Verify current plan details. Keep provider accounting for actual requested result counts. Additional Scout input for six 500-character English snippets is roughly 750 tokens or ~$0.000075 on Luna standard uncached pricing. Allow roughly $0.0001/batch and 0–2 s added as provisional estimates. No extra Scout call should be needed. Brave access varies by plan.

## 10. Feature 8 • Capture, structured tables and webpages

**Approved limits.** Up to 150 fully captured PDF pages and 100,000 retained words per document. Either limit can bind first. A document with 150 × 500 words contains 75,000 words. With 800 words/page the word limit binds earlier. The limit concerns local capture. Never send 100,000 words to the Extractor by default. Preserve separate file-size, CPU, decompression, network, memory and worker deadline defenses.

**Oversized PDFs.** Use bounded outlines, contents pages, headings and lightweight clues to choose pages before expensive extraction. Prioritize executive summary/abstract, claim-relevant sections, results/comparisons, relevant tables and figure captions, methods/limitations, then useful references/appendices. Preserve original page numbers and natural document order in retained text. Mark every skipped range and the reason. No wholesale rejection solely because the report has more than 150 pages. No assumption that page 151 is unimportant. Avoid a hidden full-document extraction disguised as pre-screening. If structure is unavailable, use a documented deterministic bounded sampling fallback and disclose uncertainty.

**Tables.** Keep pypdf and add [pdfplumber](https://github.com/jsvine/pdfplumber) for structured extraction. Bundle dependencies at build time. No separate installation by Francis. Preserve row and column relationships, table title, headers, units, currency, time base, notes, page and original cell positions where available. Separate reconstructed context from verbatim text. A synthetic Markdown row joining disconnected cells is not an exact quote from the original. Require verified original spans and reliable header association before using a number. When merged or split cells, repeated headers or page breaks leave ambiguity, withhold the ambiguous claim and surface the limitation.

**HTML.** Preserve headings, reading order, tables, lists, links, footnotes, author and publication information where present. Remove unrelated navigation, ads and boilerplate without losing meaningful qualifiers. Detect truncation and missing sections. Preserve exact normalized text locations and a traceable link to the capture. Maintain authorized access and network validation on links and redirects.

**No OCR.** Do not add Apple Vision, OCR workers, image-to-text models or scanning settings. Mark image-only files without readable text as unavailable for text analysis. For partially readable files, preserve usable text, disclose missing material and withhold values found only in images. Existing authorized alternate-copy recovery remains available.

**Cost and time.** $0 additional local API charges. Tentative ordinary-document incremental times are 0.1–3 s for structured capture and 0.01–0.2 s for normal HTML. Large table-heavy documents may take substantially longer. Measure word/page selection, parser time, total memory, timeout and omission rates separately. Network capture already existed and may carry its own charges.

## 11. Feature 10 • Deterministic verification only

Run checks as findings arrive and before release. Use the same underlying validation semantics for live and final evidence.

- Verify exact text, proper order, sentence IDs, offsets, boundaries, snapshot hashes, source ownership and run/claim identity for every quotation. Reject altered text and spans crossing omitted material.
- Validate source and citation locators. Distinguish visible attribution from an independently confirmed original. Protect against changing snapshot IDs, mixed versions, cross-source or cross-run quotation references.
- Check numbers, signs, units, denominators, currency, ranges and time periods where deterministically represented. Do not infer arithmetic, missing table relationships, causation or semantic equivalence from simple token matches. Keep derived quantities explicitly separate from literal quotations.
- Preserve duplicate and study-family warnings. Apply failure handling at quote/finding granularity. Do not admit unrelated material, bibliography-only snippets or hypotheses as outcome evidence.
- Preserve deterministic release validation and historical reconstruction. Semantic interpretation, relationship and causal caution stay with the existing Analyst. Do not describe a mechanically validated quote as independently fact-checked.

**Cost and time.** $0 additional AI spending. Target under 1 s per ordinary run for added checks. No top-five model pass, verifier selector, protected verification percentage or review agent.

## 12. Feature 11 • Budget decisions that do not block useful work unnecessarily

### Evidence behind the change

Read-only review of the 22 recent completed V2 runs found very different typical reservations and completed charges. These are medians on successful physical model calls. The ratio compares two medians, not a measure of overspending or an automatic reduction factor.

| Stage | Calls | Reserved USD | Actual USD | Typical elapsed seconds |
|---|---:|---:|---:|---:|
| Planner | 22 | 0.009403 | 0.002093 | 26.3 |
| Scout | 172 | 0.005796 | 0.001567 | 18.8 |
| Gap Analysis | 50 | 0.029041 | 0.004417 | 37.8 |
| Search Agent | 27 | 0.010174 | 0.002222 | 28.9 |
| Source Selection | 22 | 0.010980 | 0.002743 | 33.7 |
| Extractor | 366 | 0.009780 | 0.000716 | 6.4 |
| Evidence Analyst | 386 | 0.014975 | 0.000994 | 12.1 |

One follow-up was denied at $0.098177 required with $0.087128245 left. Another required $0.098321 with $0.03603743 left. These observations show how the check operates. They cannot establish the counterfactual cost or usefulness of those rounds. Current post-analysis protection can include two Gap attempts, Search Agent, multiple Scout attempts, two extractions and analysis. Some recent searches also found candidates that never reached Scout. Address both premature refusal and unprocessable late searches.

### Agreed policy

1. Separate **expected spending for planning** from **enforceable financial exposure**. The old 80/15/5 and later 85/15 proposals are superseded. No fixed reserves. No clearance to spend beyond the cap.
2. Use up to the latest 50 comparable measured calls per stage, physical model and effort. Forecast the 90th percentile, adjust for input length and integrate current-run observations. Use conservative defaults for missing, sparse or incompatible histories. Do not treat unknown usage as free. Separate obsolete route prices, materially different prompts and old single-finding workloads where they distort forecasts.
3. Authorize work progressively. Evaluate whether the next useful search can still afford screening and at least a plausible capture, extraction and analysis path. Reserve actual dispatch exposure before transport. Recompute from current durable totals as requests settle. Distinguish a future possibility from a committed call. Avoid reserving every speculative retry at once. Admit an actual retry only when allowed and affordable.
4. Keep hard call, token, provider, per-source, concurrency, run and configured model-cost ceilings. Each real request needs an enforceable upper bound using the complete adapter input, maximum allowed completion, route-specific fees and applicable context tier. A historical percentile cannot override this check. Do not silently shrink the output allowance or lower reasoning to make a model fit.
5. If a round is too large, first try a smaller useful query set, stop broad exploration or wait for pending charges to settle. Reduce concurrency near the cap. Never promise another run will fit solely because the median looks cheap. If even a single meaningful path is impossible, stop before wasting provider calls. Explain the binding resource, calculation and outstanding holds.
6. Protect existing useful commitments in this order — finish analysis on extracted evidence, extract promising captured sources, capture promising queued sources, investigate high-value citations, targeted searches, broad exploration. Keep minimum viable downstream protections. Release unused **planning** allowances as their purpose ends. Retain exposure for unknown paid outcomes.
7. Use exact nonnegative decimal amounts and atomic accounting. Count each request once. A known usage completion replaces its reservation with its audited charge. In-flight or unknown work keeps the applicable full exposure. Never guess a refund, retry unknown work or rewrite history. Preserve the existing distinction between pre-dispatch failure and truly unknown transport outcome.
8. Show estimated, committed, known spent and remaining amounts accurately. Keep API model and search/provider budgets separate. Avoid displaying unknown cost as zero. Preserve the user-selected model and effort, including during fallback and retry.

**Concrete regression.** Replay the $0.087128245 balance with a smaller feasible plan and with an infeasible one. Check behavior when an in-flight call settles, when three workers compete for the same funds, when a retry would exhaust funds, and when estimated cost is low but maximum exposure fails. Assert no transport before a durable reservation and no double-counting the same source envelope. The desired result is the best affordable plan, not unconditional authorization.

**Cost and time.** $0 for local planning. Target under 0.1 s per decision using bounded local statistics. Greater utilization can increase actual spend toward $0.20 and add research time. More useful work under the same cap is not automatically a matched-spend quality win.

## 13. Feature 12 • Live evidence in Sources So Far

Keep the existing in-research screen. Update **Sources So Far** as well as final Sources. The approved two-category design is mandatory.

| Section | Contents |
|---|---|
| **Analyzed** | All sources with admitted findings, in current source-score order. Put a subtle accent background and a small “★ Recommended” label on the top five eligible sources in each enabled direction. |
| **Promising** | Leads awaiting screening, capture, extraction or analysis. Show their actual status. They cannot receive evidence scores or the recommendation label prematurely. |

No third Recommended section, repeated source entry or general results overhaul. Preserve the existing All sources and audit trail for failed, rejected, unavailable or otherwise unadmitted items. If a source already has admitted evidence while another group is pending, keep one entry, clearly indicate the unfinished assessment and update it in place. Keep the same source IDs between categories.

Display title, publisher, date when known, score, five axes, findings, quotation roles and text, direction/relationship, limitations and source locations. Allow expanding and copying exact quotations during research. Keep long lists accessible through bounded reads and pagination or virtualization. Separate validated live findings from the immutable final release. An unfinished run is not a released brief.

Recalculate when evidence settles. Batch visible changes at about two seconds. Do not overlap reads, reset scroll, lose expanded rows or disrupt copying, text selection, keyboard focus or active interaction. Keep the last confirmed view on failure, reconnect to the same run and ignore stale responses. An update can wait until interaction ends. Preserve the current light/dark themes, contrast, accessible labels, reduced motion and narrow layouts. Use the same ranking computation for final presentation. Persist the final order with release identity.

**Cost and time.** $0 added provider cost. Target less than 0.1 s processing per normal update, around two seconds visible delay before network or interaction holds. Measure database read load and active-write contention. A UI poll must never launch research.

## 14. Models and Settings

Use a clean, easy-to-scan per-stage layout with a model selector followed by a reasoning selector. Display each physical model once. Keep a compatible level on model changes. If unavailable, show a valid choice and disclose it before saving. Fixed-mode routes can show the fixed behavior or omit the second field. Do not present one giant repeating list. No presets or bulk edits required.

| Fresh model | Supported picker choices | Standard USD per million tokens, input / cached read / 30 min write / output |
|---|---|---|
| [GPT-6 Luna](https://developers.openai.com/api/docs/models/gpt-6-luna) · gpt-6-luna | Low, Medium, High, XHigh, Max | 0.10 / 0.01 / 0.125 / 0.50 |
| [GPT-6.1 Terra](https://developers.openai.com/api/docs/models/gpt-6.1-terra) · gpt-6.1-terra | Low, Medium, High, XHigh, Max | 1.00 / 0.05 / 1.25 / 5.00 |
| [GPT-6.2 Sol](https://developers.openai.com/api/docs/models/gpt-6.2-sol) · gpt-6.2-sol | Low, Medium, High, XHigh, Max | 2.00 / 0.10 / 2.50 / 10.00 |
| [GPT-6.3 Astra](https://developers.openai.com/api/docs/models/gpt-6.3-astra) · gpt-6.3-astra | Low, Medium, High, XHigh, Max | 8.00 / 0.40 / 10.00 / 40.00 |
| MiMo v2.6 Pro and Flash | Keep existing fixed thinking behavior | Keep verified route-specific handling |

These are planning references for standard short context, checked against public documentation during planning. Recheck availability, API endpoint, JSON response mode, prices, cache retention, context limits and effort handling before implementation. Project access and behavior were not tested with paid requests. The requested fixed effort values are low, medium, high, xhigh and max. XHigh and Max are distinct. Do not offer None or persistent reasoning. Preserve the current transport unless a verified compatibility requirement justifies change.

Remove **GPT-6 Sol** and **GPT-5.6 Terra** from fresh selection. GPT-6.1 Terra replaces the older Terra option. Preserve all old names, choices, pricing and original identifiers for historical decoding. Prompt for a deliberate replacement when retired saved preferences affect fresh work. Do not silently upgrade a route, edit old runs or reset unaffected stage choices.

| Stage in Settings | Unchanged default |
|---|---|
| Planner | GPT-6 Luna XHigh |
| Scout | GPT-6 Luna High |
| Research Director, previously Gap Analysis | GPT-6 Luna XHigh |
| Search Agent | GPT-6 Luna XHigh |
| Source Selection | GPT-6 Luna XHigh |
| Exact Extractor | GPT-6 Luna High |
| Evidence Analyst | GPT-6 Luna XHigh |

A stronger Director such as Terra High is a candidate for later comparison. It was never approved as the default. No Reviewer or synthesis selector. The authoritative backend supplies physical identity, display label, supported effort and stable combined ID. Regenerate the API client, align local fallback and CLI, persist only valid pairs and freeze the resolved choice for each run. Validate outbound JSON parameters for all supported combinations. Avoid parsing labels for routing. Make credential requirements, semantic retrieval fallback and independent citation-provider configuration discoverable. Maintain hydration, keyboard interaction, narrow layouts and restart persistence.

**Preflight matters.** Current Scout allows 4,096 completion tokens, Director predecessor and Analyst 16,384, other active stages 8,192. At 16,384 tokens, standard output-only maximums for Luna, Terra, Sol and Astra are respectively $0.008192, $0.08192, $0.16384 and $0.65536. Under the prior conservative 1.5× output multiplier they become $0.012288, $0.12288, $0.24576 and $0.98304 **before input**. The $0.20 default cannot safely fund some combinations. Show the stage, allowance and budget problem before spending, with an explicit model or budget choice. Lower reasoning does not necessarily reduce the configured maximum. Do not silently assume short-context rates, remove margins or spend against a forecast. Validate request-specific upper bounds and the actual adapter settings first.

**Cost and time.** Changing the controls costs $0 in provider fees and should add no research call. At a purely illustrative 6,000 uncached input and 1,500 output tokens, standard model costs are $0.00135 Luna, $0.0135 Terra, $0.027 Sol and $0.108 Astra. These exclude cache writes and other stages. A successful V2 Luna Gap call took 37.8 s at the median. No trustworthy per-route latency estimates exist yet for the other models. Report unknowns explicitly.

## 15. Repository map and nonnegotiable preservation checks

Before writing implementation prompts, verify the checkout, active instructions and current ownership. Read [.agent/AGENTS.md](../../.agent/AGENTS.md), [plan index](../../.agent/PLANS.md), [conventions](../project/CONVENTIONS.md), [architecture](../project/ARCHITECTURE.md), [decisions](../project/DECISIONS.md), [status](../project/STATUS.md), [invariants](../research-invariants.md), [tests](../../tests/README.md) and [frontend instructions](../../frontend/AGENTS.md). For frontend code consult relevant installed Next.js docs. Check the live implementation when old prose differs. The project graph, when available, is advisory. Check freshness and verify against source.

The paths below start under backend/src/researchassistant/ unless they begin with a repository-level folder. They are entry points for tracing dependencies, not exhaustive file lists.

| Area | Starting points |
|---|---|
| Run ownership and planning | research/v2_orchestrator.py, agents/v2_initial_planner.py, agents/v2_gap_analysis.py, agents/v2_adaptive_search.py, agents/adaptive_planning.py, agents/adaptive_execution.py, agents/adaptive_handoffs.py, agents/followup_context.py, agents/post_analysis_round.py |
| Round limits and restarts | agents/round_four_authorization.py, agents/v2_round_four.py, agents/v2_stage_checkpoint.py, contracts/research_gaps.py, contracts/research_round_four.py, contracts/artifact_keys.py, storage/store_schema.py |
| Capacity, pricing and grants | providers/run_scheduler.py, providers/v2_budget.py, providers/pricing.py, providers/v2_routing.py, storage/model_accounting_store.py, agents/v2_source_selection.py, agents/pending_source_priority.py |
| Models and preferences | providers/model_choices.py, providers/model_profiles.py, providers/llm.py, platform_support/desktop_settings.py, api/http_contracts.py, api/application_services/configuration.py, api/provider_connections.py, frontend/features/preferences/model-selection.tsx, settings.ts and panel.tsx in that directory |
| Search, ranking and citations | providers/exa.py, providers/web_search.py, providers/serpsearch.py, agents/v2_discovery.py, research/discovery_policy.py, research/metadata_ranking.py, research/seed_expansion.py, providers/openalex_neighborhood.py, providers/crossref.py, providers/pubmed.py, storage/neighborhood_store.py, common/discovery_identity.py |
| Capture and retrieval | agents/capture_overlap.py, agents/v2_acquisition.py, providers/normalization.py, providers/pdf_worker.py, research/source_preview.py, evidence/source_excerpt.py, evidence/evidence_core.py |
| Findings and outcome | agents/v2_extraction.py, agents/v2_evidence_analyst.py, agents/v2_deep_analysis.py, agents/evidence_checkpoint.py, agents/v2_evidence_admission.py, agents/v2_final_output.py, contracts/model_evidence.py, storage/evidence_transactions.py, storage/v2_transactions.py |
| Live reads, results and export | api/live_progress.py, storage/source_leads.py, evidence/report_presentation.py, evidence/brief_export.py, frontend/features/research/live-sources.tsx, frontend/features/research/progress.tsx, frontend/features/results/sources-tab.tsx, frontend/features/results/source-leads.tsx |
| Packaging and generated types | backend/pyproject.toml, backend/requirements.txt, desktop/constraints.txt, desktop/build.py, frontend/scripts/generate_api_contracts.py, frontend/lib/generated/, scripts/verify_distribution.py |

### Engineering invariants

- Preserve strict typed Pydantic handoffs and annotated Python functions. Keep contracts independent of providers, agents and research. Keep storage independent of agents and research. Maintain explicit dependency injection and existing repository boundaries.
- Version changed model prompts, schemas, budgets, compiler and ranking identities. Preserve historical prompt bytes, runtime provenance, routes, approved text and release hashes. Freeze executable, resource and provider configuration identities. Reject incompatible resumes. No rewriting historical decisions to look like V3.
- All findings must belong to the same run, claim and immutable source snapshot. Enforce source-location and citation integrity in persistence and read-only display, not just during generation. Read paths never create or migrate databases. Use existing locks and backups. One SQLite connection per owner, no shared mutable worker state or network call in an open write transaction.
- Persist immutable action identity, assignment, input, attempt intent and outcome at the appropriate boundaries. Only dispatch after capacity and spend admission. Do not repeat a paid action after transport uncertainty. Preserve cancellation, owned worker cleanup, single-browser constraints, deadline enforcement, safe redirects, public-network checks and protected credential storage.
- Keep untrusted document text, external references and snippets separate from instructions. No private run content in external research queries, repository fixtures, logs or documents. Use synthetic test cases and authorized read-only replay. Never put keys in browser state, logs, generated clients, exports or source control.
- Include progress, status, history, final summary, source trails, filters, counts, Markdown/PDF/Word exports, API projections, CLI and desktop in compatibility reviews. Preserve the distinction between a relationship and a direction, between source count and study count, and between a lead and admitted evidence.

## 16. Proposed delivery order for confirmation

This is a dependency map for arranging future work, not a required number of prompts. Use cohesive separately testable changes. Confirm sequencing before treating it as final.

| Step | Work and dependency | Evidence of completion |
|---|---|---|
| 1 | Record the V2 baseline identity, preserve evaluation cases and inventory model, round, storage, prompt and provider assumptions. | Reproducible offline fixtures, no live submissions, no changes to held-out cases. |
| 2 | Extend fresh model catalog, transport, pricing and preflight, then implement Settings controls and historical compatibility. | Seven default rows intact, Astra present, retired choices safe, invalid pairs blocked. |
| 3 | Establish fresh V3 contracts and identities for six rounds, actions, findings, progress, storage and read-only history. | New writes transactional. Old readers, interrupted-run behavior, hash and migration tests pass. |
| 4 | Implement forecasts, progressive dispatch and capacity controls, retaining actual physical upper bounds. | Historical rejection scenario, affordable smaller plan, unknown exposure and contention cases pass. |
| 5 | Improve PDF, table and HTML capture. Package dependencies and use exact span maps. | Synthetic oversized, truncated, table, image-only and HTML fixtures pass. |
| 6 | Build local BM25 and BGE retrieval with fallback and shared runtime. Feed local ranking and Scout with enhanced provider excerpts. | Works offline after installation. One loaded model, stable selection, no snippet admitted. |
| 7 | Add multi-finding extraction, adaptive analysis, deterministic verification, partial failure handling, durable admission and output. | Eight findings, two groups, interrupted resume, invalid neighbors and historical exports pass. |
| 8 | Implement authoritative source scoring, direction-specific recommendations and final order. | Numeric examples match, shared studies incur no penalty, no hardcoded recommendation quota. |
| 9 | Incorporate the Director, overlapping rounds, decisions, authorization, stop rules and bounded recovery. | Five/eight/depletion triggers, early-four path, late reports, six-round limit and single pending decision tested. |
| 10 | Integrate local citation parsing, independent provider settings, alternative services and constrained original tracing. | Verified identities, duplicate paths, rate limits and one-hop automatic caps tested. |
| 11 | Connect live Analyzed and Promising views, recommendations, copying, final consistency and exports. | Keyboard, scroll, held selection, reconnect, stale reads and changing ranks verified. |
| 12 | Combined review, mock integration, full regression, packaging checks and final comparative benchmarks. | Actual test results, failures, measurements, unknowns and remaining decisions reported. |

Keep unfinished policies out of ordinary fresh execution until their readers, writers, tests and required downstream stages are compatible. Do not create a user-facing mode selector for development staging. Keep unrelated work and previous increments intact.

## 17. Testing and acceptance proposal

### Historical evidence to preserve

The diagnostic sample contained 22 completed support-only runs, including repeated topics, changing budgets and ranking versions. These are observations about existing behavior. They do not establish effectiveness on unseen claims or both directions.

- Median end-to-end time 591.05 s, median recorded model spending ~$0.06188, median 16 successful extraction calls. Search costs were separate. V2 read-only source study used imported desktop history. Do not infer the installed binary from the branch.
- 241 admitted findings. 42 met both fit ≥4 and quality ≥3. Seven runs had none at that threshold. 18 ended with a material gap. V2’s historical entailment labels were 5 Strong, 157 Partial and 79 Weak.
- One offline reorder improved the model-rated first-three sample from 14 to 28 qualifying positions out of 62. The very ratings used to rank the candidates were used to count success. This is an opportunity for better ordering, not proof of 2× quality.
- 2,299 recorded Exa results lacked snippets and abstracts. In 21 four-provider runs Exa was credited with 62 of 85 admitted recommendations. It also had greater result depth and more searches. Avoid claiming universal superiority or changing user preferences.
- Across the 22 runs, OpenAlex was absent from the selected ordinary providers and all 27 saved citation seed decisions skipped expansion. Current V2 requires OpenAlex enabled for graph work. Missing eligibility could also have mattered. Distinguish the causes.
- Last search rounds in the two most recent sampled runs returned 35 and 10 results with no Scout reviews. Respectively 34 and 10 were marked budget-limited. Record forecast error, provider waste and completed useful work rather than maximizing nominal query count.
- Reference device from the earlier inspection was an Apple M5 MacBook Air, 16 GB unified memory. A working historical baseline requires the same workload, build identity and conditions. Do not treat prior anecdotes as release measurements.

### Proposed quality measurement

Preserve [the existing evaluation protocol](../../evaluations/cases/research_quality/PROTOCOL.md) and frozen fixtures. Add a new version rather than altering old cases. Pin the baseline source and inputs before implementation. Run comparative benchmarks after the integrated product is ready. Initial correctness fixtures are allowed throughout.

1. Freeze claim groups, directions, ranking depth, version identities, model efforts, budgets, provider access, time limits and blind scoring rubric. Keep related phrasings in one split and held-out cases away from tuning. A 30-claim development pilot is a proposal for estimating variability, not a paid test authorization.
2. Compare V2, post-analysis ranking alone, retrieval changes on identical captures, and full V3. Test BM25-only, BGE-only for diagnosis and hybrid under matched input limits. Compare BGE-small with MiniLM and BGE-base at final benchmarking if feasible. Keep the chosen shipped default BGE-small until a deliberate decision changes it. Evaluate metadata-only versus enhanced discovery, capture success, useful citation gains, retries and budget forecasts separately.
3. Proposed primary metric — blinded reviewers count distinct, correctly interpreted, directly useful, exact-quote-supported findings among the first five displayed findings per claim. Freeze the reading order through nested sources before scoring. Also score the top five **sources** per enabled direction, reporting both outcomes separately. Equalize reading depth and direction allocation. Never allow eight findings in one source to produce eight independent studies.
4. Include failed and sparse-evidence cases. Score correct abstention and unsupported interpretations separately. Use two independent reviewers with adjudication when available. Do not rely on the Analyst's own grades as an independent evaluation. Include quantitative, causal, comparative and policy claims, both search directions and new topic families.
5. Report paired changes, ratio of means and a 95% interval by topic family. If V2 averages more than 2.5 useful findings in five positions, doubling on that scale is mathematically impossible. Resolve the metric before tuning. When the denominator is zero, report absolute differences. Do not claim a demonstrated doubling from a proxy, a cherry-picked subset or uncertain costs.
6. Compare matched caps and actual spending including external providers, unknown exposure, time to first admitted and first useful result, end-to-end median and tail, peak combined RAM, installed bytes, temporary and persistent disk, CPU, worker waiting, crash recovery, exact quotation integrity and duplicate-study counts. Report cold and warm starts. Test the 25% target against matched V2 time. Regression in provenance or spending controls blocks acceptance regardless of the quality score.

**Budget and authorization.** Use mocks, synthetic files and offline replay by default. Paid approval from prior work is exhausted. Future live comparisons require separate explicit authorization, a current preflight and stated worst-case model and provider exposure. No approval for a charge, public release, installer replacement or push follows from this document.

### Verification entry points

Read tests/README.md for current commands and selection requirements. Check relevant owners including slow cases. Examples under tests/ include test_stage_model_choices.py, test_model_cache_pricing.py, test_v2_phase2_routing.py, test_audit_provider_budget.py, test_v2_phase6_gap_analysis.py, test_v2_phase7_adaptive_search.py, test_v2_phase14_round_four.py, test_seed_expansion_limits.py, test_metadata_ranking.py, test_v2_phase5_acquisition_probe.py, test_pdf_worker_deadline.py, test_database_schema_integrity.py, test_v2_phase13_analyzer_admission.py, test_v2_phase11_final_output.py, test_source_leads.py and test_frontend_api_contracts.py. Add missing V3 coverage. Do not weaken existing assertions or confuse targeted checks with full acceptance.

Typical checks from the repository root in an installed development environment follow. Verify the current test map, platform and toolchain for each increment. These are future verification references.

```sh
python scripts/check_repository_boundaries.py
python -m pytest -c tests/pyproject.toml tests -m core
python -m pytest tests
python -m ruff check --config tests/pyproject.toml .
python -m ruff format --config tests/pyproject.toml --check .
git diff --check
git diff --cached --check
python frontend/scripts/generate_api_contracts.py --check
pnpm --dir frontend lint
pnpm --dir frontend exec tsc --noEmit
pnpm --dir frontend run test:hooks
RESEARCHASSISTANT_DESKTOP=1 NEXT_PUBLIC_RESEARCH_API_URL= NEXT_TELEMETRY_DISABLED=1 pnpm --dir frontend exec next build --webpack
pnpm --dir frontend run smoke:offline
npm --prefix desktop test
npm --prefix desktop run smoke:shutdown
python scripts/verify_distribution.py --constraints desktop/constraints.txt
```

For API changes regenerate canonical contracts before the drift check. Test packaged dependency and resource availability away from the developer environment. Verify model checksum, tokenizer, cold load, fallback, cancellation cleanup, offline start and failure diagnostics without requiring research credentials. Distinguish local, packaged, installed, platform-specific, signed and live acceptance.

## 18. Remaining decisions and handoff boundaries

### Product decisions still worth confirming in this chat

1. **Architecture.** Confirm the proposed extension of V2 with fresh V3 versions, reuse of Round 1 query generation and the early-depletion exception to the five-source trigger. A new paid first-round Search Agent call would have a measurable cost.
2. **Implementation order.** Confirm or revise the dependency order in §16. The next chat decides how many prompts each increment needs and supplies their complete text.
3. **Acceptance.** Confirm the primary quality metric and ordering for source-grouped results, comparable runtime baseline and conditions for claiming the target. Confirm which benchmark alternatives belong in the final test matrix. The goals themselves are agreed.

### Technical details for the future prompts to resolve explicitly

- Define deterministic thresholds for source relevance bands, confidence of trace matches, meaningful improvement and rank ties. Specify numeric rounding, missing-signal handling, neutral/mixed directions and the cap for Director-approved extensions. Keep approved weights, limits and user-visible behavior fixed.
- Distinguish source-level summaries from finding-level scores, and settle a consistent direction-specific display of five axes. Preserve exact evidence for every displayed quote. Decide how to represent rejected observations in the audit without presenting them as recommendations.
- Clarify the statistical estimator for sparse call history and output planning, actual minimum affordable work, maximum exposure under premium routes and non-duplicated source commitments. Preserve protections against an unprocessable late search.
- Verify optional API licensing, account-specific access, current prices, model file redistribution and BGE quantization artifacts during implementation. Verify shipped app size and peak memory empirically. Never claim that free local software guarantees zero runtime or zero packaging cost.
- For each future prompt specify prerequisites, changed behavior, unchanged behavior, real code owners, failure and resume paths, acceptance examples, targeted and full checks, downstream dependencies and known unknowns. Keep the requested cost and time breakdown. Ensure no increment accidentally restores a removed feature.

**Status of this file.** Comprehensive planning record through the performance-target decision. No V3 code, benchmark run, production model call or implementation prompt is included. Update this same file with later confirmations before treating the recommended details as settled.
