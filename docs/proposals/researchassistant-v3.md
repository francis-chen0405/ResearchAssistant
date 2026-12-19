# ResearchAssistant V3 — Investigate a claim

Product and engineering proposal · December 11, 2026 · Reviewed against `6741019`

## The product decision

Make a saved investigation the thing the user returns to. Each investigation holds the original claim, the questions that would settle it, a table of comparable findings, and a history of what changed. The user can narrow one question, trace a number to its source, or challenge an explanation without starting the rest of the work over.

V2 introduced repeatable search rounds. V3 should let the evidence determine **what kind of work happens next**. If a missing comparison is already in a captured table, read the table. If ten articles cite one estimate, follow it to the original. If the strongest studies disagree, compare their methods and populations. Another web search is one available action.

The first release should support a complete investigation from one sentence without requiring an intake form. Keep exact quotations, source inspection, the user's chosen research direction, and hard budgets. Use one controller for the whole investigation.

## A concrete experience

Enter **“Artificial turf costs less to maintain than natural grass.”** A compact plan appears and starts automatically under the user's saved settings. The user can edit the plan or leave it alone.

| Question | What the investigation should look for | Why it changes the answer |
|---|---|---|
| What do comparable fields actually cost each year? | Matched maintenance records, field area, use intensity, year and work included | A budget estimate and an actual expenditure answer different questions. |
| What do projections assume? | Line items, horizon, discounting, replacement assumptions | Annual upkeep and discounted ownership totals must remain separate. |
| When could the result change? | Comparable schedules, repairs, labor, infill and high-use sites | A different maintenance standard can change the comparison. |

The plan keeps the original wording visible. A result comparing household lawns remains separate from a sports-field comparison. Missing scope stays explicit. Where the user chooses a one-sided search, the report labels that scope and preserves contrary findings encountered within it.

**Illustrative first screen using saved findings from the maintenance run.** These are examples of how to present recorded estimates. Their underlying sources have not been independently audited here.

> **Some projections favor artificial turf. Actual spending for equally used fields remains unclear.**
>
> A San Diego analysis estimated annual maintenance at $21,600 for a synthetic field and $49,375 for a natural one. A separate industry comparison gave overlapping ranges. Neither example by itself resolves the cost for two fields maintained to the same standard and usage.
>
> **Most useful next step** · Find actual annual invoices for comparable facilities.

Opening either sentence displays the cited passage, exact source location, units and limitations. The comparison table separates estimates from observations. Selecting **Only actual spending** creates a narrower branch, preserves the earlier result and shows which rows still qualify. A failed search leaves that question open.

## What the saved runs reveal

I inspected the 22 most recent completed desktop runs through December 11, including the latest Exa and Serper run and the preceding 21 four-provider comparisons. The sample includes 12 turf, eight license-plate-reader and two AI claims. All used support-only search. The runs cover multiple ranking versions and budgets, with repeated questions. They are useful for diagnosis and do not constitute an independent benchmark.

| Observation | Product implication |
|---|---|
| 241 admitted findings, 42 with claim fit ≥4 and evidence quality ≥3. Seven runs had zero meeting both criteria. | Improve what gets read and extracted. Better ordering alone cannot solve those seven runs. |
| 18 of 22 runs ended with a recorded material gap. | Give each unresolved question a next action, an explicit limit and a way to revisit it. Some questions genuinely lack sufficient evidence. |
| The newest two runs retrieved 35 and 10 results in their respective final rounds. Both rounds recorded zero Scout reviews, with 34 and 10 results marked budget-limited. | Require the planner and execution scheduler to agree that useful downstream work is affordable before opening a branch. Exact binding limits still need instrumentation. |
| All 2,299 recorded Exa results lacked both a snippet and an abstract. Exa alone was credited for 24 of the 42 findings meeting the threshold. | Test bounded highlights before screening, especially for reports with uninformative titles. |
| All 27 recorded seed-selection decisions skipped citation expansion. The reason combines unavailable capability and inadequate seeds. | Show which condition prevented expansion. Evaluate navigation from verified scholarly identifiers and from named primary reports separately. |
| The later playing-time run received 12 saved suggestions, many about injuries or cost. The same Montgomery County URL had yielded a direct comparison in an earlier run. It ranked 104th and 44th on its later appearances and missed Scout both times. | Match earlier work by outcome and comparison. Reserve a small, visible route for eligible leads to compete for a fresh reading. |

### A replay that isolates the reading list

The current Sources tab presents the selection-stage recommendation order. Of 102 recommended entries, 88 had admitted evidence. I compared the first three positions per run, keeping shorter lists short. This gives 62 positions in both conditions. The comparison used stored results without fresh models or provider requests.

| Reading list | Admitted | Fit ≥4 and quality ≥3 | Weak entailment | Runs with a qualifying first pick |
|---|---:|---:|---:|---:|
| Recorded V2 order | 53 | 14 | 12 | 4 of 22 |
| Fill from admitted sources in original priority order | 62 | 14 | 17 | 5 of 22 |
| Evidence quality first, then fit | 62 | 22 | 13 | 11 of 22 |
| Combined fit and quality | 62 | 28 | 3 | 14 of 22 |

To reproduce, join each final output's surviving sources to that run's Ledger admissions by source ID. Start with ascending recommendation rank, then queue rank, missing ranks last, using stable source order. For the combined sort, use descending sum of fit and quality, then descending lower score, then descending quality. Take the original number of positions up to three. Count appearances within each run. The combined rule improved ten runs, tied eleven and lost one on the threshold count. At fit ≥3 and quality ≥3 the count went from 35 to 57. At ≥4 on both it went from 3 to 13.

**Interpretation.** The 14-to-28 improvement uses the same model ratings to rank and evaluate the sources. It measures how well the UI surfaces those ratings. It cannot demonstrate a doubling of factual accuracy, independent evidence or report usefulness. The rule is a comparison baseline. A production list also needs scope matching, independence and coverage of material differences.

## The V3 investigation engine

### 1. Turn a claim into testable questions

Extend the Planner's existing coverage specification. Each question records the exact claim component, population or setting, comparison, measurable outcome, time basis, evidence that would answer it, and a failure condition. A causal claim needs a credible comparison. A definitional claim may need only the authoritative text. Keep broad searches broad enough to find unanticipated terminology.

Start with one question for simple lookups and two to four for complex comparisons. Treat these as tunable defaults. Let the user lock a question, attach a source, exclude a class of sources or change scope. A material edit closes the previous plan revision and creates a linked run with its own identity and budget. No implicit permissions or expanded research directions.

### 2. Give each question its own search and reading strategy

Run independent questions concurrently through the existing stage scheduler. Deduplicate work across questions. A document can serve several questions from a single capture. Assign a clear purpose and stopping condition to every branch.

| Observed state | Preferred next action | Stop or pivot when |
|---|---|---|
| Only generic coverage | Search for a measurement, dataset, agency record or named evaluation | Repeated searches return the same underlying works |
| Strong source with inaccessible full text | Seek a permitted repository copy, original publisher or user-provided copy | Authorized locations are exhausted |
| Result present, comparator absent | Read neighboring pages, table headers, methods and footnotes from the same snapshot | The capture lacks that information or is truncated |
| Multiple reports cite one figure | Follow the citation, report title, DOI or named dataset to its origin | The origin is verified or unavailable |
| Comparable findings differ | Inspect definitions, denominators, period and study design, then seek a discriminating comparison | The difference is explained or remains genuinely unresolved |
| Draft goes beyond the evidence | Narrow or remove the sentence, or reopen only the affected question | Every material assertion is traceable or explicitly uncertain |

The controller should prefer actions likely to resolve a high-priority question with independent evidence at low additional cost. Begin with explicit rules and recorded reasons. Use the existing model planner for ambiguous choices. Learn a ranking policy only after accumulating independently judged outcomes.

Keep the existing four-round search ceiling in the first implementation. A reading or comparison action can run between web rounds under separate bounded allowances. Prevent duplicate action signatures and stop a branch after repeated attempts yield no new useful information. Record exhaustion, access failure, budget limits and unresolved disagreement separately.

Before each external search, protect the actual minimum downstream work for a viable candidate, including Scout, capture capacity, extraction, analysis and final checks. Reuse the durable budget owner. Compare the post-analysis estimates in `post_analysis_round.py` against actual Scout admission in `discovery_policy.py`. Preserve unknown-outcome reservations. If the branch cannot proceed, use captured material or disclose the limit.

### 3. Search within documents and across publications

- **Before capture**, test a short Exa highlight against the existing metadata-only adapter at matched query depth and spending. Rank by outcome, comparison and method. Keep low-metadata candidates eligible. Treat highlights as untrusted discovery text. Carry the changed request, costs and limits through the compiler, provider accounting and replay identity.
- **After capture**, retain exact offsets and index sections, paragraphs, table captions, row labels and units. Compare current windows against keyword retrieval, semantic retrieval and a reranked combination. Build a compact packet containing result, method and caveat passages. A summary may locate text but cannot supply a quotation.
- **Across sources**, start from an assessed result or a credible review. Use the existing OpenAlex route when configured and eligible. Follow linked public reports and datasets for nonacademic claims. Show what cited what and whether the original was actually obtained. A citation by itself conveys no agreement.
- **Across investigations**, retrieve prior titles, URLs and identifiers by matching the earlier question and requested outcome. Give verified matches a bounded chance at fresh capture. Keep a separate fresh-search comparison to detect stale results and confirmation bias. Do not carry an old judgment into a new claim.

### 4. Make the finding the unit of comparison

V2 has one Ledger admission per run and source. V3 needs multiple independently inspectable findings from a single source. A paper might report one outcome for all participants and a different outcome for a subgroup. A city report might contain annual and lifetime costs. Both distinctions must survive extraction and display.

| Object | Minimum information | Integrity rule |
|---|---|---|
| Investigation revision | Parent, exact claim, scope, allowed directions, provider and budget identity | A narrower question creates a new revision |
| Research question | Evidence requirements, priority, current state, missing information | Scope changes are visible |
| Work and study | Publication identifiers, dataset links, cohort or site, overlap status | Uncertain links stay uncertain |
| Finding | Outcome, comparison, value, units, period, design, uncertainty, limitations, relationship | Every populated fact has a same-run exact passage or verified table location |
| Assertion | Text, linked findings, scope, conflicts and verification result | An unverified assertion cannot appear as a verified conclusion |
| Action record | Reason, input IDs, reserved resources, output IDs and stop reason | Resume replays settled work and preserves uncertain spend |

Represent unavailable fields explicitly. A model must never guess a missing denominator. For tables, retain the row and column headers, footnotes and page alongside the cell. If reading order is ambiguous, offer the page for inspection and withhold the numerical comparison. Protect the current release path by introducing versioned finding and assertion records alongside immutable V2 artifacts.

### 5. Explain agreement and disagreement

Use a single comparison pass after independent reading. Group findings by outcome, setting, comparator, denominator and time basis. Within each group, connect reports that use the same underlying study. Keep reviews linked to included studies when verifiable. Never treat unknown independence as confirmed replication.

Classify a difference as a scope mismatch, a difference in measurement or method, a genuinely conflicting comparable result, or unresolved. Display the evidence for that classification. Avoid an overall percentage voting on the claim. Source count and statistical significance alone cannot resolve the disagreement.

Write the shortest answer that preserves the key distinction. A separate verification pass sees each material sentence and its source passages. It checks direction, quantities, scope, inference and omitted contrary evidence. It can request one targeted repair, narrow a sentence or withhold it. Deterministic checks still validate ownership, quotations, arithmetic, permitted references and release. If the model check fails or cannot run, fall back to individually admitted findings and disclose the missing synthesis check.

### 6. Make the investigation reusable

The desktop should open on the answer and the comparison that matters most. Show **What we know**, **Where results differ** and **What is missing**. Below that, let the reader choose the evidence table, the original sources or the research history. Place the exact passage beside the selected row. Keep the technical audit accessible without making the reader start there.

Three actions make this a different product:

- **Trace this number** follows a reported figure back to the original record and flags copies.
- **Investigate this difference** runs a focused comparison of two findings, returning a narrower explanation or a named unresolved gap.
- **Update this investigation** checks for new evidence and relevant publication notices. Show added, superseded and unchanged findings, with an explanation of any conclusion change. Require an explicit refresh for live work. Preserve prior versions.

A completed run stays readable offline. Local filtering and exploration incur no provider costs. Before a new paid branch, display the remaining authorized budget and expected scope. Do not silently turn on new providers or research directions.

## What to borrow from existing products and studies

The following sources support design choices. Vendor descriptions establish available workflows. Benchmark effects belong to the tested tasks and cannot predict ResearchAssistant's gain.

| Reference | What to adopt | What to test here |
|---|---|---|
| [ChatGPT deep research](https://help.openai.com/en/articles/10500283-deep-research-in-chatgpt) and [Consensus High effort](https://help.consensus.app/en/articles/11740827-how-to-use-high-effort-in-consensus) | Editable plans, live steering and targeted subquestions | Can a user correct a mistaken interpretation without repeating unrelated work? |
| [Elicit screening](https://support.elicit.com/en/articles/14759154-systematic-reviews-in-elicit), [Elicit columns](https://support.elicit.com/en/articles/14758162-create-and-save-columns-in-elicit) and [NotebookLM tables](https://blog.google/innovation-and-ai/models-and-research/google-labs/notebooklm-data-tables/) | Criteria with supporting passages and editable comparisons across documents | Can someone verify a reported number and its scope in under a minute? |
| [ResearchRabbit](https://learn.researchrabbit.ai/en/articles/12454547-how-to-explore-a-paper-s-citations-later-work-in-researchrabbit) and [PaperQA2](https://www.futurehouse.org/research/engineering-blog-journey-to-superhuman-performance-on-scientific-tasks) | Citation navigation from useful papers and passage reranking | Compare original studies retrieved per fixed budget against another keyword query. PaperQA2 observed better recall with little change in precision. |
| [Exa Search](https://exa.ai/docs/reference/search) and [Anthropic contextual retrieval](https://www.anthropic.com/research/contextual-retrieval) | Short highlights for screening and reranking passages in captured documents | Anthropic measured top-20 retrieval failures of 5.7% versus 1.9% in its own experiment. Test highlights and passage ranking separately. PaperQA2 found smaller gains from changing embedding approaches once reranking was active. |
| [OpenScholar](https://www.nature.com/articles/s41586-025-10072-4) and [FIRE](https://aclanthology.org/2025.findings-naacl.158/) | Reopen retrieval when verification reveals missing evidence | Does the revision fix unsupported sentences without producing unrelated sources? |
| [Anthropic Research](https://www.anthropic.com/research/multi-agent-research-system) and [Google Research](https://research.google/blog/towards-a-science-of-scaling-agent-systems-when-and-why-agent-systems-work/) | Parallelize independent investigations and centralize dependent judgments | Compare with a single planner under equal spend. Coordination can hurt sequential reasoning and raise token use. |
| [Cochrane data collection](https://www.cochrane.org/authors/handbooks-and-manuals/handbook/current/chapter-05) and [synthesis](https://www.cochrane.org/authors/handbooks-and-manuals/handbook/current/chapter-12) | Group reports by study and compare compatible measurements | Seed duplicate publications, different units and overlapping cohorts into regression cases. |
| [Crossref Retraction Watch](https://www.crossref.org/documentation/retrieve-metadata/retraction-watch/) | Link updates to exact identifiers and record when checked | Distinguish corrections, retractions, unresolved identifiers and missing coverage. A missing notice cannot certify validity. |
| [ALCE](https://aclanthology.org/2023.emnlp-main.398/), [SciFact-Open](https://aclanthology.org/2022.findings-emnlp.347/) and [DeepResearch Bench](https://arxiv.org/abs/2506.11763) | Score retrieval, citation support, completeness and report quality separately | Use human judgments on the actual report. Keep paper-level and sentence-level denominators distinct. |

## Build order

Start with one complete user journey for a comparative claim. The first milestone is a working flow from editable question to evidence table, verified short answer and a focused follow-up. Use frozen captures for this milestone. A reading-list reorder is a cheap control condition, insufficient for a V3 release.

| Milestone | Existing code to extend | Demonstration required |
|---|---|---|
| 1. Read and compare | `agents/v2_extraction.py`, `research/source_preview.py`, `agents/v2_evidence_analyst.py`, `contracts/model_evidence.py`, `frontend/features/results` | Extract several findings from one report. Open the correct original passage from each. Separate actuals, estimates and incompatible units. |
| 2. Plan and steer | `agents/v2_initial_planner.py`, `agents/v2_gap_analysis.py`, `research/v2_orchestrator.py`, `frontend/features/research` | A comparison creates distinct questions. Editing one preserves the original claim, prior result and unaffected question history. |
| 3. Choose the next action | `agents/adaptive_execution.py`, `agents/post_analysis_round.py`, `research/discovery_policy.py`, `providers/v2_budget.py` | Given a blocked source, a missing table and a real disagreement, choose three different actions. A search with no affordable reading path never starts. |
| 4. Improve discovery | `providers/exa.py`, `research/metadata_ranking.py`, `research/seed_expansion.py`, `storage/saved_source_suggestions.py` | Recover relevant low-information documents under matched budgets. Measure additional independent studies and wasted captures. |
| 5. Verify and revisit | `agents/v2_final_output.py`, `evidence/report_review.py`, `evidence/brief_export.py`, `frontend/features/history` | Unsupported quantities and scope shifts fail closed. A focused update explains changes. Export and reopen both versions. |

Backend paths above are under `backend/src/researchassistant`. Introduce a V3 policy and contracts for fresh runs. Keep the V2 reader and original signed-off text intact. Extend the current scheduling, journal and acquisition owners. Test cancellation, budget exhaustion, unavailable graph providers, duplicate studies, untrusted document text, interrupted requests, relaunch and historical exports at every milestone.

## How to decide whether quality doubled

**Primary target** — at least twice as many distinct, independently judged useful findings per claim under equal spend, at the same reading depth. Blind reviewers see the first five findings from each system in randomized order, with links to their evidence. Count a finding only when it directly addresses a prespecified question, has adequate methods for the inference, is accurately supported and adds a distinct result. Repeated reports of one study, restated conclusions and artificially split estimates earn no extra credit. Preserve the sign of evidence and credit useful counterexamples.

1. Extend the [existing quality protocol](../../evaluations/cases/research_quality/PROTOCOL.md) with a new version. Keep its original cases and hashes intact. Use the six development topics to tune. Add fresh held-out claims across quantitative comparisons, causal claims, policy documents, uncertain claims and sparse evidence. Keep alternate phrasings in the same split. Start with a 30-claim blind pilot and use its variance to size a separate confirmation set.
2. Freeze the current V2 baseline, provider availability, directions, model routes, cost limits and time limits. Compare V2, V2 with reading-list changes only, V3 reading and synthesis on identical captures, then full V3. Interleave live runs to reduce time bias. Include failed runs and record actual model and provider exposure separately. Unknown cost prevents an equal-cost claim.
3. Have two reviewers independently score the findings and adjudicate disagreements. Separately check citation completeness across the whole answer, unsupported assertions, appropriate abstention, duplicate studies, time to a useful answer, user preference and total cost. Include claims where an honest answer is insufficient evidence. Do not reward extra content on those cases.
4. Report the paired mean difference, ratio of means, and a 95% interval resampling by topic family. If the baseline exceeds 2.5 useful findings in five slots, doubling on this scale is impossible. Declare that before tuning and evaluate a separately defined time-to-verified-answer goal. Never substitute a different metric after seeing results.
5. Call the target demonstrated only when the lower confidence bound reaches 2× on independent data, citation support and abstention do not regress, and integrity tests pass. Separately target a halving of median time for a reader to locate and verify a decisive comparison. A successful ranking replay or a faster screen alone does not establish overall product quality.

This proposal changes no runtime behavior. The historical audit used saved records only. No paid V3 comparisons or independent human scoring have been performed.
