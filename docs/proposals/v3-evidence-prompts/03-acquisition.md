# Phase 03 · Recover readable papers and preserve study identity

Work in the existing ResearchAssistant checkout. Implement and verify **only Phase 03** in this session. Build on Phases 01–02. Consume the merged works and alternate locations from discovery. Obtain the best permitted text for each work and make partial access explicit.

## How to work

Use **GPT-6 Luna High** subagents (`gpt-6-luna`, effort `high`) as much as possible. Give each helper a small, self-contained brief and exclusive file ownership. Parallelize independent work within available slots. Reuse helpers for follow-ups.

- Assign one helper the NCBI identifier, PubMed metadata and PMC structured-text adapters with compact synthetic responses.
- Assign a second helper the OpenAlex and Unpaywall location resolver, document versions and conflicting-identity fixtures.
- Assign a third helper the capture fallback, linked-work and restart paths. Have it implement agreed lifecycle changes and the accounting regression.

You own source and study identity, eligibility for each retrieval route, trust boundaries, document provenance and integration with the existing capture owner. Verify findings against the relevant code and review every diff. If helpers are unavailable, continue directly and disclose it. Delegation applies only to this coding session. Keep the app’s model choices and budgets separate.

**Conserve usage.** Check `git status --short` first. Preserve existing edits and earlier phases. Use targeted symbol searches, short excerpts and the relevant handoff. Avoid broad scans, duplicate reads and duplicate tests. Open only the anchors needed for the current change. Use only the sections on recovering papers and the public API references in `docs/proposals/v3-evidence-quality.md` if context is missing. Backend paths below are relative to `backend/src/researchassistant/`. Before frontend edits, read `frontend/AGENTS.md` and only the applicable installed Next.js guidance. Use temporary fixtures and mock transports. Keep credentials, personal history and raw research data out of the repository.

## Target behavior

A browser check replaced a paper whose permitted BioC response contained 230 passages. A three-word footer replaced a PubMed abstract of 1,684 characters. The publisher and PubMed records for that work occupied positions one and eight on a single results page. These observations motivate fixtures. They are not live dependencies or universal content-length requirements.

## Implementation

1. Follow the work selected in Phase 02 from `research/v3_source_flow.py` or `research/v3_link_flow.py` through `agents/v3_capture.py` and `providers/acquisition.py`. Reuse the existing adapters, mapping, transport controls and journal. Verify how discovery identifiers and alternate URLs survive selection. A direct result and a citation pointing to the same work must share one acquisition owner.
2. Build an ordered, bounded set of eligible locations. Prefer a verified direct full-text link or an authorized structured article endpoint. Support NCBI BioC for eligible PMC articles, PubMed EFetch for abstracts and identifier resolution, OpenAlex content links when available, and Unpaywall DOI lookups for alternate open locations. Verify only the official fields, terms, limits, required contact configuration and costs needed for the implemented paths. Keep unconfigured routes unavailable. Do not send a claim to a service that needs only a public identifier.
3. Separate work identity from access location and version. Retain the DOI, PMID and PMCID mappings, publisher copy, repository manuscript, preprint, access date and any conflicts. Do not conflate a correction, commentary, replication or related study with its parent. Conflicting strong identifiers require explicit resolution. Never count two versions as independent corroboration. Retain useful DOI and title metadata for Phase 05 lineage checks.
4. Verify returned identifiers and the final target before accepting a document. Parse text, headings, tables, notes and page or section locations into the existing mapped snapshot format. Preserve original text and exact offsets for quote verification. Distinguish full text, abstract only, excerpt only and unavailable text. An abstract can support only what it explicitly says. Never silently combine an abstract, a different manuscript and a publisher PDF into one quoted source.
5. Use the Phase 01 content check on every route. On an unusable location, try the next eligible copy within the work's existing attempt and deadline allowance. Use Wigolo for eligible pages and Firecrawl only for eligible conversion failures. Stop on access restrictions for that route. Preserve URL and redirect validation, private-network protections, safe parsing, payload limits, cancellation, approved retention and redaction. Prevent circular fallback, retried credentials failures and duplicate billing.
6. Charge each actual lookup, download, preflight or conversion according to its existing transport and billing contract. Record call counts separately from known fees and unknown exposure. Keep zero paid fallback disabled, historical one-call plans intact, and fresh runs within the increased request limits and unchanged estimate. A free provider allowance is not an unlimited local budget. Never consume a discovery reservation as a download without a matching authorization.
7. Record the chosen version, attempted locations, failure reasons and durable receipts before handoff. Make replay resume at the first unresolved safe step. Reuse completed captures, retain unknown dispatches and release unused funding once. Allow source selection to backfill if every location fails. Give Phase 04 a single deduplicated work queue.

## Focused verification

Run the smallest relevant test selection once, by test name or node ID. Extend existing fixtures where possible. Rerun only affected failures after fixes. No full suite, live research runs or paid requests. Start with matching fixtures in `tests/test_v3_capture_replay.py`, `test_v3_firecrawl_fallback.py`, `test_v3_pdf_capture.py` and `test_v3_link_flow.py`.

- Simulate a browser check followed by a valid structured article and a footer followed by an abstract. Verify a quote against each mapping and prove the abstract is labeled.
- Resolve publisher, PubMed and linked versions of one paper under concurrent arrival. Verify one work, preserved location history and no duplicate extraction. A conflicting DOI must remain separate.
- Interrupt between failed primary capture and authorized fallback. Confirm replay, exhausted or disabled fallback, unknown outcome handling and conservation of calls and money.

## Handoff

Report changed files, the exact checks and outcomes, remaining risks and any decisions the next phase relies on. Include the location order, identity rules, access-level labels, what remains unverified with live providers and the exact point at which extraction can begin. Leave the changes uncommitted. Do not push, install the desktop app or start the next phase.
