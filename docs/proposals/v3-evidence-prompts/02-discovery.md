# Phase 02 · Use Exa and Google Scholar in a shared shortlist

Work in the existing ResearchAssistant checkout. Implement and verify **only Phase 02** in this session. Build on Phase 01. Keep its verification, unusable-source handling and budget protections. Use Exa more deliberately and give strong results from other eligible providers a fair chance before spending the capture budget.

## How to work

Use **GPT-6 Luna High** subagents (`gpt-6-luna`, effort `high`) as much as possible. Give each helper a small, self-contained brief and exclusive file ownership. Parallelize independent work within available slots. Reuse helpers for follow-ups.

- Delegate Exa payloads, excerpt receipts and cost/capability checks to one helper.
- Delegate Google Scholar adapter discovery, opt-in wiring and mocked response fixtures to another helper. Give it exclusive ownership of the relevant provider configuration edits.
- Delegate provider-specific query compilation, candidate merging and offline ranking fixtures to a third helper. Split the assignment into follow-ups if necessary.

You own provider allocation, cross-provider ordering, shared search contracts, spending policy and the integration of direct and linked selection. Verify findings against the relevant code and review every diff. If helpers are unavailable, continue directly and disclose it. Delegation applies only to this coding session. Keep the app’s model choices and budgets separate.

**Conserve usage.** Check `git status --short` first. Preserve existing edits and earlier phases. Use targeted symbol searches, short excerpts and the relevant handoff. Avoid broad scans, duplicate reads and duplicate tests. Open only the anchors needed for the current change. Use only the sections on saved runs, Quick search and Google Scholar in `docs/proposals/v3-evidence-quality.md` if context is missing. Backend paths below are relative to `backend/src/researchassistant/`. Before frontend edits, read `frontend/AGENTS.md` and only the applicable installed Next.js guidance. Use temporary fixtures and mock transports. Keep credentials, personal history and raw research data out of the repository.

## Target behavior

Of 313 Exa result rows across 13 histories, all 313 lacked a usable Scout excerpt. Only one history completed. In that run, Exa used two of eight permitted requests. The first Exa page filled the direct target before 54 rows from four other providers were screened. Treat this as a selection bias. More Exa calls must improve the candidate pool without giving any provider automatic priority at final admission.

## Implementation

1. Trace `agents/v3_search.py`, `research/query_compiler.py`, `research/v3_pages.py`, `agents/v3_discovery.py` and `research/v3_source_flow.py` selectively. Check which controls the frontend sends. Derive behavior from actual direction, target, metadata depth, caps and provider settings. The backend depth field alone does not identify the UI preset. Preserve custom configurations and saved resume settings.
2. Give Exa two distinct initial jobs when appropriate and affordable. Use a scholarly publication query for original research and a general query for reports or alternative terminology. For a typical Quick research claim, try ten results each, one OpenAlex query and one Scholar or subject-specific query. Treat roughly half of initial searches going to Exa as an experiment. Skip unavailable or irrelevant lanes. Never silently enable a provider. Respect both requested directions. Higher depths should earn additional searches from unresolved evidence gaps.
3. Verify only the current official provider fields and prices needed for the adapter. Wire Exa's publication category and bounded highlights through the compiler allowlist, `providers/exa.py`, scoped optional fields, `providers/v3_excerpts.py`, normalized receipts and replay identities. Verify the capability, price and retention flags end to end. Use metadata-only search when extras are unavailable. Preserve exclusion rules. Record why excerpts are missing. Never use a snippet as a verified quotation. Charge through `providers/query_prices.py` and the existing ledger, including results beyond ten.
4. Implement one optional Google Scholar route. Prefer the existing Serper account if its Scholar interface, entitlement and response shape are verifiable. Otherwise add an opt-in SerpApi Scholar adapter with a separate key. Keep Serper web, SERP Search and SerpApi distinct. Normalize titles, authors, dates, snippets, resources, alternate versions and citation identifiers where available. Count pagination and citation calls separately. Avoid direct Scholar scraping. Keep the route disabled when credentials, entitlement or pricing are unknown. Use recorded or synthetic fixtures if live access is absent.
5. Compile short Boolean concepts for lexical APIs. Avoid quoting full Director instructions. Use semantic prose where supported and query by title or DOI when known. Route PubMed to biomedical work, arXiv to relevant preprints and Brave or ordinary Serper to useful web coverage. Retain negative and mixed evidence. Preserve provider errors separately from empty results.
6. Merge candidate pages before allocating the full source target. Define a bounded collection window or equivalent deterministic admission rule, with reserved room for late pages. Merge DOI, PMID, PMCID and strong bibliographic matches. Flag conflicting IDs, retain all locations and origins, and avoid merging unrelated similar titles. Combine ranks across providers with a reproducible rule such as reciprocal rank fusion. Limit repeated votes from one provider. Rerank a small joint shortlist on directness, method, credibility and coverage. Reuse existing Scout and selection budgets.
7. Apply one usable-source target per direction per round across direct and linked work. Retain a separate expansion ceiling. Deduplicate before reserving and backfill rejected captures. Record actual zero results, no usable excerpt, duplicate, quota skip, late arrival and provider failure separately. Freeze shortlist inputs, deterministic tie breaks and routing choices for replay. Expose provider counts for unique works, screened items and usable captures without crediting a shared study twice.

## Focused verification

Run the smallest relevant test selection once, by test name or node ID. Extend existing fixtures where possible. Rerun only affected failures after fixes. No full suite, live research runs or paid requests. Select relevant cases from `tests/test_v3_excerpts.py`, `test_v3_pages.py`, `test_query_compiler.py`, `test_v3_scout.py` or `test_v3_source_flow.py`.

- Replay a first page with five acceptable hits and four other ready pages with 54 rows. Reverse arrival order inside the same collection window. A stronger later paper must compete and the same frozen pool must produce the same shortlist.
- Verify a publication request with real-shaped highlights, an unavailable-extras fallback, Scholar disabled and quota exhaustion. Confirm exact request identity and charges on replay.
- Supply a duplicate through two providers and a linked citation. One work may have several locations. Linked work cannot overfill the shared target.

## Handoff

Report changed files, the exact checks and outcomes, remaining risks and any decisions the next phase relies on. Give one example query allocation and a compact breakdown of discovery, screening and selection. Identify any provider that remains fixture-only. Pass the candidate identity and location contract to Phase 03. Leave the changes uncommitted. Do not push, install the desktop app or start the next phase.
