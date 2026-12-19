# 19 · Add independently authorized citation providers

Connect citation and exact metadata services to the existing provider controls, accounting and evidence pipeline. Work in the existing ResearchAssistant checkout. Complete this increment and its tests, then stop. Leave changes uncommitted.

Read the **shared instructions and checks** in `docs/proposals/v3-implementation-prompts/README.md` and §§3, 7–9, 12, 14–15 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Apply them to this prompt. Preserve earlier work. No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

**Prerequisites** — 03, 06, 11, 17 and 18 define provider settings, financial admission, parsing, search authority and quota ownership.

**Start here** — `providers/crossref.py`, `providers/openalex_neighborhood.py`, `providers/openalex.py`, `providers/pubmed.py`, `providers/discovery_transport.py`, `research/seed_expansion.py`, `contracts/discovery_capabilities.py`, `storage/discovery_store.py`, `storage/neighborhood_store.py`, `api/provider_connections.py`, `platform_support/credential_store.py`, `frontend/features/preferences/panel.tsx`.

## Work

1. Implement and test a capability table and adapters for Crossref exact DOI/bibliographic validation, OpenAlex references/citing/related, Semantic Scholar contexts/intent/related when permitted, OpenCitations incoming/outgoing links, and PubMed/PMC citation links using supported IDs. Verify current official endpoints, terms, rate and retention limits, credentials, plan eligibility and maximum charges during implementation. Use only permitted capabilities and permitted storage. Preserve exact replay evidence or keep that capability unavailable with a reason. Test unavailable services with synthetic adapter fixtures. No Scite, heavy server, mandatory purchase or credential probes.
2. Respect independent per-provider citation permission, global expansion opt-out, native key presence and disabled text lanes. Select one suitable method at a time by identifier, relation, availability, permitted cost and stable configured precedence. Prefer local exact data, then a provider-native ID match. Reuse valid known responses. Never fan out to every provider. Separate ordinary PubMed searches from citation actions. Do not silently activate OpenAlex.
3. Use the shared balances for physical text searches, metadata, pages, retries and graph work. Enforce provider caps, authorization, absolute deadlines, rate limits and overload cooldown. Model lookup intent, reservation, exact sanitized response identity, parser receipt and candidate acceptance separately. Reject forged replay, mismatched IDs, cross-provider substitutions and duplicate pagination. Missing transport outcomes stop dispatch. Known failures may use another eligible method under remaining authority.
4. Feed candidates through 18 and ordinary evidence gates. Keep backward, forward and related provenance without fabricated query text. Record disabled, missing identity, no useful reference, duplicate, depth, quota, budget, provider failure and interrupted statuses. An unresolved citation can request a normal Director-authorized round through the Search Agent. Trace-only actions cannot use web fallback. Never send document bodies, private annotations or secrets in queries.

## Acceptance cases

- Test all adapters with valid, unsupported, malformed, rate-limited, duplicate, empty and altered responses. Exercise exact DOI conflicts and denied storage. Count charged lookups even if no candidate survives.
- Select OpenAlex only for citations with Exa and Serper text. Test the inverse, all-disabled, missing credentials and an ordinary provider call consuming the last shared allowance. Verify zero unauthorized sends.
- Restart before and after a physical request, refuse unknown replay, keep private headers out of every projection, and admit a valid forward candidate only via captured text.

## Verification and handoff

Run the starting tests below and all new cases. Also run the Base, Full and UI checks in the README, including relevant slow cases.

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

**Hand off** — Give prompts 20–23 a per-provider capability matrix, credential and rate requirements, skip codes and tested versus unavailable distinctions. Report actual checks, limits, failures and unmeasured items.
