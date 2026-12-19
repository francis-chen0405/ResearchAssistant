# V3 prompt 10 · Citation providers and original-source tracing

Connect verified references, explicitly attributed originals and authorized services to the shared evidence pipeline without duplicate acquisition.

Work in the existing ResearchAssistant checkout. Execute only phase 10. Complete parts 10A and 10B in order as one assignment. Carry each part’s results into the next and give one final response after all parts. Implement and verify the work, preserve earlier changes and leave it uncommitted for review.

## How to divide the work

You are powered by GPT 6.3 Astra High. Usage goes very fast. Keep doing some hands-on Astra work. But, use `gpt-6.1-terra` helpers with task-appropriate effort when suitable (usually high), preferably for a moderate amount, such as for searching in general! Retain Astra for hard reasoning.

Apply this to the coding session only. Keep ResearchAssistant’s research model settings and budgets independent. If the requested helpers are unavailable, continue the work directly and say so. Verify delegated findings against the checkout before relying on them.

## Before starting

Read the shared instructions and checks in `docs/proposals/v3-prompts-01-12/README.md` and §§3, 5, 7–12, 14–15 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Follow the repository guidance linked there. Part numbers in this prompt belong to the 12-phase series. Short backend paths start under `backend/src/researchassistant/`.

No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

## 10A · Connect local references and trace attributed originals

Implement local citation nomination, exact original-source tracing and a shared, restartable pursuit ledger.

**Dependencies** — 05B–06B, 07A, 08A and 09B provide links, local retrieval, explicit pointers, assessed scores and shared action dispatch. Use provider doubles until 10B.

**Start here** — `research/seed_expansion.py`, `common/discovery_identity.py`, `contracts/neighborhood.py`, `contracts/neighborhood_results.py`, `storage/neighborhood_store.py`, `evidence/paper_identity.py`, `agents/v2_extraction.py`, `agents/v2_discovery.py`, `agents/v2_acquisition.py`.

### Work

1. Link markers, DOIs, exact URLs and footnotes to mapped passages and bibliography entries in the current document. Preserve parent, original context, cited/citing/related relation, all stable identifiers and uncertainty. Screen at most 100 references per source locally. Do not fetch each reference or scan saved captures for clues.
2. A citation seed needs an actionable pointer or usable provider identity and qualifies when any one condition holds. Accept quality and relevance ≥4 on the same admitted finding, entailment ≥4 with identifiable references, highly relevant direct attribution, a plausible explicit material-gap match, or a valid Director request. Score candidates by claim relevance 35%, importance to cited passage 25%, gap utility 20%, credibility indicators 15%, novelty 5%. Use local signals, omit unavailable weights and renormalize. Prefer backward and forward opportunities over related works. Break ties by specific link context then stable identity. Citation count cannot establish quality or agreement.
3. Allow six automatic source investigations per run, up to three unique pursuits per seed across citation directions, and one automatic generation. A separately attributed trace permits up to two promising originals per document at one generation. Follow direct pointers. For optional academic resolution require an exact identifier with consistent metadata or exact normalized full title, matching first author and year, one unique record and no conflicting identifiers. Record ambiguous matches as unresolved. No dedicated web search, fuzzy title hunt or AI investigator.
4. The proposed ceiling permits one explicit Director grant per run for one additional citation or trace target from one identified parent, at a maximum total depth of two. Keep the 100-reference, recovery and all global/provider caps. No recursive grants. Deduplicate aliases before taking slots. For a dual-qualified candidate retain both origins, debit applicable distinct-target limits once each, and schedule only one acquisition. Cycles and duplicate nominations never reset counts. Freeze visits and quota decisions before dispatch.
5. Rejoin normal Scout, capture, selection, extraction and admission immediately. Preserve reporting sources, prefer an equivalently verified original for display with its own citation and flag material value/unit/scope/attribution discrepancies. No silent quote swaps, penalties or new cross-source agent.

### Acceptance cases

- Verify each nomination condition independently, including a negative case with quality and relevance on different findings. Test references 100/101, seeds 6/7, targets 3/4 and traces 2/3. A→B→A must stop. A→B→C requires the one valid grant.
- Reconcile DOI, URL and provider aliases across search, citation and trace. Restart between quota debit and acquisition. Prove one capture, both parent links and no duplicate charge.
- Withhold two plausible title matches. Retain a reporting source and its original with different denominators and no score change.

### Focused checks

```sh
python -m pytest tests/test_seed_expansion_limits.py \
  tests/test_seed_expansion_review.py \
  tests/test_seed_expansion_runtime.py \
  tests/test_exact_body_mirrors.py \
  tests/test_study_lineage.py \
  tests/test_graph_neighbor_adaptive_handoffs.py
```

**Cost and elapsed time** — Local matching costs $0 in API fees. Straightforward trace resolution is estimated at 0.1–3 s before normal processing. Provider and downstream costs are separate. Automatic citation pursuits cannot exceed 18.

## 10B · Add independently authorized citation providers

Connect citation and exact metadata services to the existing provider controls, accounting and evidence pipeline.

**Dependencies** — 02B, 04A, 06C, 09B and 10A define provider settings, financial admission, parsing, search authority and quota ownership.

**Start here** — `providers/crossref.py`, `providers/openalex_neighborhood.py`, `providers/openalex.py`, `providers/pubmed.py`, `providers/discovery_transport.py`, `research/seed_expansion.py`, `contracts/discovery_capabilities.py`, `storage/discovery_store.py`, `storage/neighborhood_store.py`, `api/provider_connections.py`, `platform_support/credential_store.py`, `frontend/features/preferences/panel.tsx`.

### Work

1. Implement and test a capability table and adapters for Crossref exact DOI/bibliographic validation, OpenAlex references/citing/related, Semantic Scholar contexts/intent/related when permitted, OpenCitations incoming/outgoing links, and PubMed/PMC citation links using supported IDs. Verify current official endpoints, terms, rate and retention limits, credentials, plan eligibility and maximum charges during implementation. Use only permitted capabilities and permitted storage. Preserve exact replay evidence or keep that capability unavailable with a reason. Test unavailable services with synthetic adapter fixtures. No Scite, heavy server, mandatory purchase or credential probes.
2. Respect independent per-provider citation permission, global expansion opt-out, native key presence and disabled text lanes. Select one suitable method at a time by identifier, relation, availability, permitted cost and stable configured precedence. Prefer local exact data, then a provider-native ID match. Reuse valid known responses. Never fan out to every provider. Separate ordinary PubMed searches from citation actions. Do not silently activate OpenAlex.
3. Use the shared balances for physical text searches, metadata, pages, retries and graph work. Enforce provider caps, authorization, absolute deadlines, rate limits and overload cooldown. Model lookup intent, reservation, exact sanitized response identity, parser receipt and candidate acceptance separately. Reject forged replay, mismatched IDs, cross-provider substitutions and duplicate pagination. Missing transport outcomes stop dispatch. Known failures may use another eligible method under remaining authority.
4. Feed candidates through 10A and ordinary evidence gates. Keep backward, forward and related provenance without fabricated query text. Record disabled, missing identity, no useful reference, duplicate, depth, quota, budget, provider failure and interrupted statuses. An unresolved citation can request a normal Director-authorized round through the Search Agent. Trace-only actions cannot use web fallback. Never send document bodies, private annotations or secrets in queries.

### Acceptance cases

- Test all adapters with valid, unsupported, malformed, rate-limited, duplicate, empty and altered responses. Exercise exact DOI conflicts and denied storage. Count charged lookups even if no candidate survives.
- Select OpenAlex only for citations with Exa and Serper text. Test the inverse, all-disabled, missing credentials and an ordinary provider call consuming the last shared allowance. Verify zero unauthorized sends.
- Restart before and after a physical request, refuse unknown replay, keep private headers out of every projection, and admit a valid forward candidate only via captured text.

### Focused checks

```sh
python -m pytest tests/test_openalex_neighborhood.py \
  tests/test_seed_expansion_runtime.py \
  tests/test_seed_expansion_limits.py \
  tests/test_neighborhood_planning.py \
  tests/test_discovery_transport_bounds.py \
  tests/test_provider_attempt_integrity.py \
  tests/test_metadata_cost_reservations.py \
  tests/test_mlp2_credentials.py
```

**Cost and elapsed time** — Typical lookup estimate 1–5 s before throttling and downstream work. Prices are provider-specific. Eighteen historical Luna extraction/analysis pairs would be about $0.031 alone, within the model cap. Report actual uncertainty.

## Verify the complete phase

Run the focused tests above, new regressions and all relevant slow cases. Run the **Base, Full and UI** checks from the shared README against the combined changes. Recheck affected paths after fixes. Report actual results, failures, skipped checks, limits and anything unmeasured.

## Final response

Start with **What changed for V3**. Explain in plain English what you actually built or fixed, how it worked before, and what changes now. Give one concrete example from this prompt’s checks. Say whether users can see the change today or whether a later prompt still needs to connect it. If the work only prepared tests or a baseline, say what that enables and what stayed unchanged.

Trace a work found through two routes. Explain the saved origins, number of acquisitions, costs and any service that remains unavailable.

Include these details in the same response.

- **Implementation and compatibility** — Name the important files or components, what each does, the key decision you made and which existing behavior you preserved.
- **Verification** — Give the exact commands and outcomes, including failures, skips, unrun checks and reasons. Distinguish mocked tests, packaged behavior, installed behavior and live research.
- **Cost and time** — Separate measured values from estimates. Include model and provider costs in USD, elapsed seconds and relevant RAM or disk changes. Say what remains unknown.
- **Remaining work** — Identify limitations, assumptions, unresolved blockers and what the next prompt can safely rely on. Mention any unfinished part of this prompt explicitly. Do not claim a gain you did not verify.

### Phase-specific results to include

- **10A** — For 10B, provide the typed lookup and pursuit interfaces, identity threshold, quota ledger and skip-reason vocabulary.
- **10B** — For 11A–12A, provide a per-provider capability matrix, credential and rate requirements, skip codes and tested versus unavailable distinctions.
