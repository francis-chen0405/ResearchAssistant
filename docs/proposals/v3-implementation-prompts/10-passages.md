# 10 · Select exact, claim-relevant passages

Implement one deterministic passage-selection step between capture and the Exact Extractor. Work in the existing ResearchAssistant checkout. Complete this increment and its tests, then stop. Leave changes uncommitted.

Read the **shared instructions and checks** in `docs/proposals/v3-implementation-prompts/README.md` and §§2, 4–5, 10–12 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Apply them to this prompt. Preserve earlier work. No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

**Prerequisites** — 07–09 supply the span map and shared search engine. 06 owns affordability. Connect to both early and final analysis.

**Start here** — `evidence/source_excerpt.py`, `evidence/evidence_core.py`, `research/source_preview.py`, `agents/v2_extraction.py`, `agents/evidence_checkpoint.py`, `agents/v2_deep_analysis.py`, `contracts/extraction.py`, `providers/llm.py`, `providers/pricing.py`.

## Work

1. Build approximately 200-word windows with about 50 words of overlap. Respect sentences, sections, tables, headers, units, methodology, caveats and omitted ranges. Store ordered snapshot/hash, sentence ID and exact original offsets per segment. For very long units bound bytes and tokens, preserve locators for safe subdivisions and explicitly withhold anything unverifiable. Never decode a quote from the index.
2. Query with the exact claim, recorded terms/synonyms, measurements, comparisons and outstanding gap requirements. Merge duplicates before scoring. No model-generated expansion or extra pass. For the proposed normalization, order FTS hits by ascending BM25 and convert ranks to 1/rank with equal scores sharing rank. An evaluated nonmatch is zero. Clamp cosine to [−1,1] and map to [0,1]. Use the best match per family across distinct inputs. Keep no-gap or unavailable families absent and renormalize the remaining weights.
3. Weight semantic 30%, keyword 25%, gap relevance 20%, evidence/comparison cues 15% and question-appropriate section 10%. Define bounded, testable cue dictionaries and ratios, including method and limitation cues. No reward for agreement. Resolve ties by original position then stable ID. Merge overlaps once and include justified adjacent context within bounds.
4. Proposed bands use the completed pre-analysis 0–100 preview relevance. Below 40 allow 1–2 passages, 40–69 allow 3–5, 70–89 allow 6–8. At 90+ require multiple distinct relevant sections or measurements for exceptional 9–12, otherwise use high. A missing preview falls in the normal band with an explicit unknown. For reproducibility use the lower end of each range plus one slot per additional distinct high-value section or gap beyond the first, capped at the range maximum. Select only useful distinct windows up to the upper limit. Send a short retained document intact when it fits.
5. Replace the fresh 8,000-byte view with a versioned, measured bound. Prove up to 12 ordinary windows can fit with real numbering, UTF-8, schema, adapter and necessary downstream context. Trim only whole optional units under tighter limits. Freeze selected spans, scores, effective mode, omissions and input digest before dispatch. Reuse on retry and resume.

## Acceptance cases

- Check both rank directions, ties, disabled semantics, no gaps, repeated terms, short sources, a late result and a distant limitation. Test band edges 39/40, 69/70 and 89/90.
- Exercise 100,000 words, one very long sentence, non-ASCII text, adjacent omitted pages and a table with a footnote. Round-trip every selected offset. Test both a full 12-window fit and an explicitly constrained request.
- Restart after selection with changed available resources. Preserve exact frozen inputs or refuse incompatible resume. Never rerank for an output repair.

## Verification and handoff

Run the starting tests below and all new cases. Also run the Base and Full checks in the README, including relevant slow cases.

```sh
python -m pytest tests/test_claim_source_previews.py \
  tests/test_report_extraction_review.py \
  tests/test_fresh_quote_occurrences.py \
  tests/test_preview_selection_bounds.py \
  tests/test_source_loss_recovery.py \
  tests/test_discrimination_extraction_budget.py
```

**Cost and elapsed time** — $0 local fees. Measure the shared 0.2–3 s estimate with 09. At planning Luna rates, one 200-word passage is about $0.000027 of uncached input and 3–5 about $0.00008–0.00013, excluding overhead and output.

**Hand off** — Give prompt 12 the frozen selection, relevance band, original locators, real input-size checks and omission reasons. Report actual checks, limits, failures and unmeasured items.
