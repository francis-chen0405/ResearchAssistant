# 11 · Improve provider excerpts, local ranking and Scout

Implement richer discovery context through the current provider, ranking and Scout paths. Work in the existing ResearchAssistant checkout. Complete this increment and its tests, then stop. Leave changes uncommitted.

Read the **shared instructions and checks** in `docs/proposals/v3-implementation-prompts/README.md` and §§2, 4, 9, 12, 15 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Apply them to this prompt. Preserve earlier work. No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

**Prerequisites** — 06 and 09 supply shared reservations and local scoring. Keep discovery text isolated from the passage and evidence stores.

**Start here** — `providers/exa.py`, `providers/web_search.py`, `providers/serpsearch.py`, `providers/pubmed.py`, `research/query_execution.py`, `research/discovery_policy.py`, `research/metadata_ranking.py`, `storage/query_retrieval_store.py`, `agents/v2_discovery.py`, `contracts/discovery_v2.py`, `contracts/metadata_ranking.py`.

## Work

1. Verify current public docs, plan-dependent capability, request syntax, limits, permitted retention and maximum charge before enabling optional fields. Request query-relevant Exa highlights targeting 500 characters and cap them locally per result. Consume up to five additional Brave snippets where supported, retaining ordinary descriptions. Preserve Serper organic snippets, SerpSearch visible descriptions and available provider abstracts separately. Distinguish absent fields, empty results, malformed responses and provider failure.
2. Keep the ordinary metadata path when additional text is unavailable, unsupported or cannot be safely priced. No default contents fetch, summary endpoint, second Scout call or hidden fallback request. Count every permitted attempt, requested result depth and premium in the shared provider journal. Retain frozen page bytes where permitted, response hashes, parser receipts, exact query/lane and provider provenance. Unknown dispatch is terminal for further transport.
3. Strip formatting safely, bound UTF-8 and tokens, deduplicate repeated excerpts and prevent excerpt instructions from changing tasks. Extend the existing rank sidecar with a versioned bounded relevance contribution using shared BM25/BGE. The proposed bonus is at most five points per work on a 100-point scale, with zero adjustment for missing text. Preserve provider fairness, identity conflicts, source types and early counterevidence/gap opportunities.
4. Pass the most useful nonredundant text to the existing Scout prompt, labeled untrusted and discovery-only. Retain the exact claim, material gaps, batches of at most six fresh candidates, two-attempt maximum, first-page fairness and rolling capture overlap. Keep historical layouts and policies. Neither snippets nor abstracts can become Ledger quotes.

## Acceptance cases

- Mock each provider with supported and unsupported settings, oversized Unicode, missing descriptions, HTML, repeated text, conflicting DOI anchors and adversarial instructions. Confirm local rank and actual Scout payload both use eligible text, and missing metadata is neutral.
- Ensure the first eligible page per provider precedes deeper pages, tighter limits prevail and restarting after a page or Scout intent never duplicates a completed or uncertain request.
- Try to admit an exact snippet with no owned capture. Assert rejection. Confirm six-item bounds and old 8/15/20 replay.

## Verification and handoff

Run the starting tests below and all new cases. Also run the Base and Full checks in the README, including relevant slow cases.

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

**Hand off** — Give prompts 16–19 the discovery sidecar, explicit fallback states and provider accounting evidence. Give prompt 24 a controlled metadata-only comparison. Report actual checks, limits, failures and unmeasured items.
