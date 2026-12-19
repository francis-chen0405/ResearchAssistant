# V3 prompt 02 · Model choices, pricing and Settings

Connect the model catalog, transport and budget preflight to a seven-stage Settings dialog with safe handling of existing preferences.

Work in the existing ResearchAssistant checkout. Execute only phase 02. Complete parts 02A and 02B in order as one assignment. Carry each part’s results into the next and give one final response after all parts. Implement and verify the work, preserve earlier changes and leave it uncommitted for review.

## How to divide the work

You are powered by GPT 6.3 Astra High. Usage goes very fast. Keep doing some hands-on Astra work. But, use `gpt-6.1-terra` helpers with task-appropriate effort when suitable (usually high), preferably for a moderate amount, such as for searching in general! Retain Astra for hard reasoning.

Apply this to the coding session only. Keep ResearchAssistant’s research model settings and budgets independent. If the requested helpers are unavailable, continue the work directly and say so. Verify delegated findings against the checkout before relying on them.

## Before starting

Read the shared instructions and checks in `docs/proposals/v3-prompts-01-12/README.md` and §§4, 7, 12–15 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Follow the repository guidance linked there. Part numbers in this prompt belong to the 12-phase series. Short backend paths start under `backend/src/researchassistant/`.

No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

## 02A · Implement model choices, pricing and preflight

Implement the backend V3 model catalog and request validation, including compatibility readers and an offline preflight.

**Dependencies** — 01A has pinned the unchanged baseline. Keep the V3 catalog internal until the fresh workflow is complete.

**Start here** — `providers/model_choices.py`, `providers/model_profiles.py`, `providers/v2_routing.py`, `providers/v2_factory.py`, `providers/llm.py`, `providers/pricing.py`, `providers/v2_budget.py`, `api/profile_preflight.py`, `runtime/cli.py`, `docs/model-settings.md`.

### Work

1. Define one authoritative catalog with physical provider/model, display name, supported effort, fixed thinking where applicable, stable combined ID, endpoint capabilities, price policy and version. Cover gpt-6-luna, gpt-6.1-terra, gpt-6.2-sol and gpt-6.3-astra at low, medium, high, xhigh and max. Retain MiMo v2.6 Pro and Flash with their existing behavior. No None or persistent reasoning. Keep GPT-6 Sol and GPT-5.6 Terra for historical decoding only in V3.
2. Check the public official model, pricing and API docs linked in §14 during implementation. Record the date, endpoint, JSON mode, allowed parameters, context tiers, cache read/write retention, premiums and rate basis. Treat the planning table as provisional. No authenticated probes. Preserve existing transport where compatible. Keep unverified combinations identifiable and unavailable with an actionable reason. Never invent support or prices. Never substitute another model or effort automatically.
3. Bind valid choices through CLI, backend validators, route selection, adapter payload and exact resume identity. Maintain old price and enum decoders. Calculate complete request upper bounds with Decimal, adapter/schema overhead, configured maximum output, applicable rate tiers and existing safety margins. Use discounts only with verified usage. Maintain 4,096 Scout, 16,384 Director/Analyst and 8,192 other active stage completion allowances unless the live owner documents a tighter bound.
4. Extend Planner-only preflight to catch impossible configured stages before spending. Distinguish a guaranteed impossibility from a conditional large request. Name the stage, model, allowance, cap, binding resource and explicit remedy. Recheck actual requests at dispatch. Do not shrink output or reasoning automatically.

### Acceptance cases

- Check serialized requests or explicit unavailability for every one of the 20 GPT pairs and both MiMo choices across stages. Include alternate JSON paths, invalid IDs, missing credentials, long contexts, cache writes, stale prices, historical reads and incompatible resume.
- With the §14 illustrative rates, Astra output alone is $0.65536 at 16,384 tokens. Sol at 1.5× output is $0.24576. Both exceed $0.20 before input. Assert zero sends under these fixtures. Test a permitted cheaper request too.

### Focused checks

```sh
python -m pytest tests/test_stage_model_choices.py \
  tests/test_model_cache_pricing.py \
  tests/test_v2_phase2_routing.py \
  tests/test_audit_provider_budget.py \
  tests/test_cli_configuration_redaction.py
```

**Cost and elapsed time** — $0 for configuration and preflight. The illustrative 6,000 input and 1,500 output examples cost $0.00135, $0.0135, $0.027 and $0.108 in catalog order. New route latencies remain unknown.

## 02B · Build the seven-stage Settings dialog

Implement the V3 Settings experience and its native preference, CLI and API round trip.

**Dependencies** — 02A supplies catalog, stable IDs and validation. Exercise the new UI with the internal V3 composition and mocked APIs.

**Start here** — `platform_support/desktop_settings.py`, `platform_support/credential_store.py`, `api/http_contracts.py`, `api/application_services/configuration.py`, `api/provider_connections.py`, `api/routes/settings.py`, `runtime/cli.py`, `frontend/features/preferences/model-selection.tsx`, `frontend/features/preferences/settings.ts`, `frontend/features/preferences/panel.tsx`, `frontend/features/preferences/use-preferences.ts`, `frontend/features/preferences/use-configuration.ts`.

### Work

1. Build seven compact, labeled rows. Default Planner, Research Director, Search Agent, Source Selection and Evidence Analyst to Luna XHigh. Default Scout and Exact Extractor to Luna High. Research Director inherits compatible Gap Analysis preferences. Keep the old key readable. No Reviewer, synthesis, verification, presets or bulk controls.
2. Show each physical model once per row, followed by supported reasoning values in order. Preserve a compatible effort. For incompatible effort show a valid proposed value and disclose the change before save. Show fixed thinking for MiMo. Require an explicit replacement for a retired saved model before fresh research, retaining all other choices. Never route by display text.
3. Use the backend catalog and validated pair IDs for hydration, edits, CLI, fallback data, persistence and restart. Regenerate types. Failed hydration must offer retry without overwriting old preferences. Keep stale requests, imports and saves from replacing newer user changes. Show price-limit and missing-credential errors at the relevant stage.
4. Add a local semantic retrieval switch with fallback status and independent citation-provider choices for Crossref, OpenAlex, Semantic Scholar, OpenCitations and PubMed/PMC. Respect the existing expansion opt-out. New external permissions start off. Show unavailable providers and reasons pending part 10B. Preserve ordinary provider choices. Route any new keys through the existing idle-only native credential machinery. Use simulated credentials in tests.

### Acceptance cases

- Round-trip all seven defaults, Max versus XHigh, a retired choice in one row, fixed-mode transitions, invalid pair rejection and restart. Check the underlying outbound model with doubles.
- Select Exa and Serper for text and OpenAlex only for citations. Toggle semantic retrieval independently. Verify no saved preference sends a request or reveals a key.
- Exercise narrow screens, light/dark contrast, keyboard and focus return, reduced motion, failed/late hydration, concurrent configuration refresh and a cancelled edit.

### Focused checks

```sh
python -m pytest tests/test_phase3_settings.py \
  tests/test_stage_model_choices.py \
  tests/test_mlp2_credentials.py \
  tests/test_frontend_api_contracts.py \
  tests/test_api_module_split.py \
  tests/test_service_lifecycle_atomicity.py
```

**Cost and elapsed time** — $0 and zero additional research calls. Measure settings open/save time locally. Inference time depends on the chosen route.

## Verify the complete phase

Run the focused tests above, new regressions and all relevant slow cases. Run the **Base, Full and UI** checks from the shared README against the combined changes. Recheck affected paths after fixes. Report actual results, failures, skipped checks, limits and anything unmeasured.

## Final response

Start with **What changed for V3**. Explain in plain English what you actually built or fixed, how it worked before, and what changes now. Give one concrete example from this prompt’s checks. Say whether users can see the change today or whether a later prompt still needs to connect it. If the work only prepared tests or a baseline, say what that enables and what stayed unchanged.

Show what happens when a user chooses a model and effort, including how an unaffordable or retired choice is handled.

Include these details in the same response.

- **Implementation and compatibility** — Name the important files or components, what each does, the key decision you made and which existing behavior you preserved.
- **Verification** — Give the exact commands and outcomes, including failures, skips, unrun checks and reasons. Distinguish mocked tests, packaged behavior, installed behavior and live research.
- **Cost and time** — Separate measured values from estimates. Include model and provider costs in USD, elapsed seconds and relevant RAM or disk changes. Say what remains unknown.
- **Remaining work** — Identify limitations, assumptions, unresolved blockers and what the next prompt can safely rely on. Mention any unfinished part of this prompt explicitly. Do not claim a gain you did not verify.

### Phase-specific results to include

- **02A** — For 02B and 04A, provide the catalog, validated pairs, unavailable capabilities, preflight API and price assumptions.
- **02B** — For 03A, 06A, 10B and 12A, provide the preference schema, provider capability states, UI evidence and migration examples.
