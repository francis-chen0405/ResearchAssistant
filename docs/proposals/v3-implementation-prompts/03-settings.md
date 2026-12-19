# 03 · Build the seven-stage Settings dialog

Implement the V3 Settings experience and its native preference, CLI and API round trip. Work in the existing ResearchAssistant checkout. Complete this increment and its tests, then stop. Leave changes uncommitted.

Read the **shared instructions and checks** in `docs/proposals/v3-implementation-prompts/README.md` and §§4, 7, 12–15 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Apply them to this prompt. Preserve earlier work. No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

**Prerequisites** — 02 supplies catalog, stable IDs and validation. Exercise the new UI with the internal V3 composition and mocked APIs.

**Start here** — `platform_support/desktop_settings.py`, `platform_support/credential_store.py`, `api/http_contracts.py`, `api/application_services/configuration.py`, `api/provider_connections.py`, `api/routes/settings.py`, `runtime/cli.py`, `frontend/features/preferences/model-selection.tsx`, `frontend/features/preferences/settings.ts`, `frontend/features/preferences/panel.tsx`, `frontend/features/preferences/use-preferences.ts`, `frontend/features/preferences/use-configuration.ts`.

## Work

1. Build seven compact, labeled rows. Default Planner, Research Director, Search Agent, Source Selection and Evidence Analyst to Luna XHigh. Default Scout and Exact Extractor to Luna High. Research Director inherits compatible Gap Analysis preferences. Keep the old key readable. No Reviewer, synthesis, verification, presets or bulk controls.
2. Show each physical model once per row, followed by supported reasoning values in order. Preserve a compatible effort. For incompatible effort show a valid proposed value and disclose the change before save. Show fixed thinking for MiMo. Require an explicit replacement for a retired saved model before fresh research, retaining all other choices. Never route by display text.
3. Use the backend catalog and validated pair IDs for hydration, edits, CLI, fallback data, persistence and restart. Regenerate types. Failed hydration must offer retry without overwriting old preferences. Keep stale requests, imports and saves from replacing newer user changes. Show price-limit and missing-credential errors at the relevant stage.
4. Add a local semantic retrieval switch with fallback status and independent citation-provider choices for Crossref, OpenAlex, Semantic Scholar, OpenCitations and PubMed/PMC. Respect the existing expansion opt-out. New external permissions start off. Show unavailable providers and reasons pending 19. Preserve ordinary provider choices. Route any new keys through the existing idle-only native credential machinery. Use simulated credentials in tests.

## Acceptance cases

- Round-trip all seven defaults, Max versus XHigh, a retired choice in one row, fixed-mode transitions, invalid pair rejection and restart. Check the underlying outbound model with doubles.
- Select Exa and Serper for text and OpenAlex only for citations. Toggle semantic retrieval independently. Verify no saved preference sends a request or reveals a key.
- Exercise narrow screens, light/dark contrast, keyboard and focus return, reduced motion, failed/late hydration, concurrent configuration refresh and a cancelled edit.

## Verification and handoff

Run the starting tests below and all new cases. Also run the Base, Full and UI checks in the README, including relevant slow cases.

```sh
python -m pytest tests/test_phase3_settings.py \
  tests/test_stage_model_choices.py \
  tests/test_mlp2_credentials.py \
  tests/test_frontend_api_contracts.py \
  tests/test_api_module_split.py \
  tests/test_service_lifecycle_atomicity.py
```

**Cost and elapsed time** — $0 and zero additional research calls. Measure settings open/save time locally. Inference time depends on the chosen route.

**Hand off** — Give prompts 04, 09, 19 and 23 the preference schema, provider capability states, UI evidence and migration examples. Report actual checks, limits, failures and unmeasured items.
