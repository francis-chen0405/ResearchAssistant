# V3 prompt 06 · Local retrieval, passage selection and Scout

Package BM25 and BGE, use them to select exact passages, and improve discovery and Scout with bounded provider text.

Work in the existing ResearchAssistant checkout. Execute only phase 06. Complete parts 06A, 06B and 06C in order as one assignment. Carry each part’s results into the next and give one final response after all parts. Implement and verify the work, preserve earlier changes and leave it uncommitted for review.

## How to divide the work

You are powered by GPT 6.3 Astra High. Usage goes very fast. Keep doing some hands-on Astra work. But, use `gpt-6.1-terra` helpers with task-appropriate effort when suitable (usually high), preferably for a moderate amount, such as for searching in general! Retain Astra for hard reasoning.

Apply this to the coding session only. Keep ResearchAssistant’s research model settings and budgets independent. If the requested helpers are unavailable, continue the work directly and say so. Verify delegated findings against the checkout before relying on them.

## Before starting

Read the shared instructions and checks in `docs/proposals/v3-prompts-01-12/README.md` and §§1–2, 4–5, 7, 9–12, 15, 17 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Follow the repository guidance linked there. Part numbers in this prompt belong to the 12-phase series. Short backend paths start under `backend/src/researchassistant/`.

No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

## 06A · Package BM25 and a shared BGE runtime

Build the offline lexical and semantic retrieval engine used by passages, discovery and references.

**Dependencies** — 02B–05B define semantic preferences, frozen identity, resource budgets and normalized inputs. Both retrieval methods belong in the first implementation.

**Start here** — `common/resources.py`, `research/pipeline_compatibility.py`, `providers/run_scheduler.py`, `api/live_service.py`, `runtime/application_runtime.py`, `backend/pyproject.toml`, `backend/requirements.txt`, `desktop/build.py`, `desktop/constraints.txt`, `scripts/verify_distribution.py`.

### Work

1. Use temporary SQLite FTS5 BM25 and BAAI/bge-small-en-v1.5 with ONNX Runtime. Verify the specific export, weights, tokenizer, license/redistribution, quantization and target platform from authoritative public sources. Prefer a validated quantized CPU build for Apple Silicon. Pin artifact hashes, revision, input formatting, pooling, normalization, maximum sequence length, tokenizer and runtime. Add a reproducible build-time resource step and notices, without a training stack, developer cache requirement, manual installation, first-run download or hosted embedding API.
2. Load at most one shared session per active research process. Implement bounded queued batches, cancellation, resource cleanup, backpressure, thread limits and within-run embedding reuse keyed by exact input and model identity. Use a single owner for each SQLite connection, private ephemeral indexes and bounded caches. Avoid simultaneous models per worker and duplicate unbounded document copies.
3. Verify offline FTS capability at startup. When semantics are disabled or unavailable use keyword retrieval and return a reason. If neither method works, surface a typed failure and keep other work safe. Missing or corrupt required build assets must fail package verification even if runtime fallback works. If distribution rights or a genuine artifact remain unavailable, complete the implementation and fixture path, report the unresolved shipping gate and never invent a checksum.
4. Bind the effective mode to a retrieval checkpoint. Reuse completed results after restart. Do not reinterpret a frozen selection if local capability changes. Rebuild disposable indexes only from owned immutable inputs and compatible versions. Clean temporary files on completion, error and cancellation.

### Acceptance cases

- Run FTS and a real pinned packaged embedding smoke offline in an unrelated directory. Validate dimensions, finite output, tokenizer behavior, query versus passage formatting and a fixed reference vector within declared tolerance. Label any doubles explicitly.
- Start competing Scout, passage and citation jobs. Assert one load, bounded batches, cache isolation across runs and no orphan files on abort. Exercise disabled semantics, missing FTS, corrupt weights, tokenizer drift and incompatible resume.
- Measure cold/warm startup, peak memory and installed footprint including shared native libraries without counting them twice. Leave comparative model benchmarking to 12B.

### Focused checks

```sh
python -m pytest tests/test_distribution_resources.py \
  tests/test_repository_boundaries.py \
  tests/test_run_scheduler.py \
  tests/test_desktop_shutdown.py \
  tests/test_v2_resume_integrity.py
```

**Cost and elapsed time** — $0 embedding API fees. 0.2–3 s per ordinary source is the combined estimate for 06A–06B. The earlier 34 MB figure covers weights only. Track the complete <250 MB installed and <500 MB peak RAM deltas.

## 06B · Select exact, claim-relevant passages

Implement one deterministic passage-selection step between capture and the Exact Extractor.

**Dependencies** — 05A–06A supply the span map and shared search engine. 04A owns affordability. Connect to both early and final analysis.

**Start here** — `evidence/source_excerpt.py`, `evidence/evidence_core.py`, `research/source_preview.py`, `agents/v2_extraction.py`, `agents/evidence_checkpoint.py`, `agents/v2_deep_analysis.py`, `contracts/extraction.py`, `providers/llm.py`, `providers/pricing.py`.

### Work

1. Build approximately 200-word windows with about 50 words of overlap. Respect sentences, sections, tables, headers, units, methodology, caveats and omitted ranges. Store ordered snapshot/hash, sentence ID and exact original offsets per segment. For very long units bound bytes and tokens, preserve locators for safe subdivisions and explicitly withhold anything unverifiable. Never decode a quote from the index.
2. Query with the exact claim, recorded terms/synonyms, measurements, comparisons and outstanding gap requirements. Merge duplicates before scoring. No model-generated expansion or extra pass. For the proposed normalization, order FTS hits by ascending BM25 and convert ranks to 1/rank with equal scores sharing rank. An evaluated nonmatch is zero. Clamp cosine to [−1,1] and map to [0,1]. Use the best match per family across distinct inputs. Keep no-gap or unavailable families absent and renormalize the remaining weights.
3. Weight semantic 30%, keyword 25%, gap relevance 20%, evidence/comparison cues 15% and question-appropriate section 10%. Define bounded, testable cue dictionaries and ratios, including method and limitation cues. No reward for agreement. Resolve ties by original position then stable ID. Merge overlaps once and include justified adjacent context within bounds.
4. Proposed bands use the completed pre-analysis 0–100 preview relevance. Below 40 allow 1–2 passages, 40–69 allow 3–5, 70–89 allow 6–8. At 90+ require multiple distinct relevant sections or measurements for exceptional 9–12, otherwise use high. A missing preview falls in the normal band with an explicit unknown. For reproducibility use the lower end of each range plus one slot per additional distinct high-value section or gap beyond the first, capped at the range maximum. Select only useful distinct windows up to the upper limit. Send a short retained document intact when it fits.
5. Replace the fresh 8,000-byte view with a versioned, measured bound. Prove up to 12 ordinary windows can fit with real numbering, UTF-8, schema, adapter and necessary downstream context. Trim only whole optional units under tighter limits. Freeze selected spans, scores, effective mode, omissions and input digest before dispatch. Reuse on retry and resume.

### Acceptance cases

- Check both rank directions, ties, disabled semantics, no gaps, repeated terms, short sources, a late result and a distant limitation. Test band edges 39/40, 69/70 and 89/90.
- Exercise 100,000 words, one very long sentence, non-ASCII text, adjacent omitted pages and a table with a footnote. Round-trip every selected offset. Test both a full 12-window fit and an explicitly constrained request.
- Restart after selection with changed available resources. Preserve exact frozen inputs or refuse incompatible resume. Never rerank for an output repair.

### Focused checks

```sh
python -m pytest tests/test_claim_source_previews.py \
  tests/test_report_extraction_review.py \
  tests/test_fresh_quote_occurrences.py \
  tests/test_preview_selection_bounds.py \
  tests/test_source_loss_recovery.py \
  tests/test_discrimination_extraction_budget.py
```

**Cost and elapsed time** — $0 local fees. Measure the shared 0.2–3 s estimate with 06A. At planning Luna rates, one 200-word passage is about $0.000027 of uncached input and 3–5 about $0.00008–0.00013, excluding overhead and output.

## 06C · Improve provider excerpts, local ranking and Scout

Implement richer discovery context through the current provider, ranking and Scout paths.

**Dependencies** — 04A and 06A supply shared reservations and local scoring. Keep discovery text isolated from the passage and evidence stores.

**Start here** — `providers/exa.py`, `providers/web_search.py`, `providers/serpsearch.py`, `providers/pubmed.py`, `research/query_execution.py`, `research/discovery_policy.py`, `research/metadata_ranking.py`, `storage/query_retrieval_store.py`, `agents/v2_discovery.py`, `contracts/discovery_v2.py`, `contracts/metadata_ranking.py`.

### Work

1. Verify current public docs, plan-dependent capability, request syntax, limits, permitted retention and maximum charge before enabling optional fields. Request query-relevant Exa highlights targeting 500 characters and cap them locally per result. Consume up to five additional Brave snippets where supported, retaining ordinary descriptions. Preserve Serper organic snippets, SerpSearch visible descriptions and available provider abstracts separately. Distinguish absent fields, empty results, malformed responses and provider failure.
2. Keep the ordinary metadata path when additional text is unavailable, unsupported or cannot be safely priced. No default contents fetch, summary endpoint, second Scout call or hidden fallback request. Count every permitted attempt, requested result depth and premium in the shared provider journal. Retain frozen page bytes where permitted, response hashes, parser receipts, exact query/lane and provider provenance. Unknown dispatch is terminal for further transport.
3. Strip formatting safely, bound UTF-8 and tokens, deduplicate repeated excerpts and prevent excerpt instructions from changing tasks. Extend the existing rank sidecar with a versioned bounded relevance contribution using shared BM25/BGE. The proposed bonus is at most five points per work on a 100-point scale, with zero adjustment for missing text. Preserve provider fairness, identity conflicts, source types and early counterevidence/gap opportunities.
4. Pass the most useful nonredundant text to the existing Scout prompt, labeled untrusted and discovery-only. Retain the exact claim, material gaps, batches of at most six fresh candidates, two-attempt maximum, first-page fairness and rolling capture overlap. Keep historical layouts and policies. Neither snippets nor abstracts can become Ledger quotes.

### Acceptance cases

- Mock each provider with supported and unsupported settings, oversized Unicode, missing descriptions, HTML, repeated text, conflicting DOI anchors and adversarial instructions. Confirm local rank and actual Scout payload both use eligible text, and missing metadata is neutral.
- Ensure the first eligible page per provider precedes deeper pages, tighter limits prevail and restarting after a page or Scout intent never duplicates a completed or uncertain request.
- Try to admit an exact snippet with no owned capture. Assert rejection. Confirm six-item bounds and old 8/15/20 replay.

### Focused checks

```sh
python -m pytest tests/test_v2_discovery_provider_adapters.py \
  tests/test_v2_metadata_pages.py \
  tests/test_metadata_ranking.py \
  tests/test_v2_ranked_scout.py \
  tests/test_scout_batch_plans.py \
  tests/test_metadata_cost_reservations.py \
  tests/test_capture_overlap.py
```

**Cost and elapsed time** — Roughly 750 additional input tokens for six 500-character excerpts, about $0.000075 at the planning Luna rate. Allow around $0.0001 and 0–2 s extra per batch. Provider extras require separate verified pricing.

## Verify the complete phase

Run the focused tests above, new regressions and all relevant slow cases. Run the **Base, Full and Package** checks from the shared README against the combined changes. Recheck affected paths after fixes. Report actual results, failures, skipped checks, limits and anything unmeasured.

## Final response

Start with **What changed for V3**. Explain in plain English what you actually built or fixed, how it worked before, and what changes now. Give one concrete example from this prompt’s checks. Say whether users can see the change today or whether a later prompt still needs to connect it. If the work only prepared tests or a baseline, say what that enables and what stayed unchanged.

Trace one discovery excerpt and one captured passage. Explain which can be quoted and what happens when semantic retrieval is unavailable.

Include these details in the same response.

- **Implementation and compatibility** — Name the important files or components, what each does, the key decision you made and which existing behavior you preserved.
- **Verification** — Give the exact commands and outcomes, including failures, skips, unrun checks and reasons. Distinguish mocked tests, packaged behavior, installed behavior and live research.
- **Cost and time** — Separate measured values from estimates. Include model and provider costs in USD, elapsed seconds and relevant RAM or disk changes. Say what remains unknown.
- **Remaining work** — Identify limitations, assumptions, unresolved blockers and what the next prompt can safely rely on. Mention any unfinished part of this prompt explicitly. Do not claim a gain you did not verify.

### Phase-specific results to include

- **06A** — For 06B, 06C and 10A, provide a callable offline interface, resource manifest, diagnostics and measured platform limitations.
- **06B** — For 07A, provide the frozen selection, relevance band, original locators, real input-size checks and omission reasons.
- **06C** — For 09A–10B, provide the discovery sidecar, explicit fallback states and provider accounting evidence. For 12B, provide a controlled metadata-only comparison.
