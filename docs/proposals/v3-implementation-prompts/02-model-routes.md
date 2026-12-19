# 02 · Implement model choices, pricing and preflight

Implement the backend V3 model catalog and request validation, including compatibility readers and an offline preflight. Work in the existing ResearchAssistant checkout. Complete this increment and its tests, then stop. Leave changes uncommitted.

Read the **shared instructions and checks** in `docs/proposals/v3-implementation-prompts/README.md` and §§12, 14–15 of `docs/proposals/ResearchAssistant-V3-Prompt-Planning.md`. Apply them to this prompt. Preserve earlier work. No live research, paid calls, changes to personal data, app replacement, public release, commit or push.

**Prerequisites** — 01 has pinned the unchanged baseline. Keep the V3 catalog internal until the fresh workflow is complete.

**Start here** — `providers/model_choices.py`, `providers/model_profiles.py`, `providers/v2_routing.py`, `providers/v2_factory.py`, `providers/llm.py`, `providers/pricing.py`, `providers/v2_budget.py`, `api/profile_preflight.py`, `runtime/cli.py`, `docs/model-settings.md`.

## Work

1. Define one authoritative catalog with physical provider/model, display name, supported effort, fixed thinking where applicable, stable combined ID, endpoint capabilities, price policy and version. Cover gpt-6-luna, gpt-6.1-terra, gpt-6.2-sol and gpt-6.3-astra at low, medium, high, xhigh and max. Retain MiMo v2.6 Pro and Flash with their existing behavior. No None or persistent reasoning. Keep GPT-6 Sol and GPT-5.6 Terra for historical decoding only in V3.
2. Check the public official model, pricing and API docs linked in §14 during implementation. Record the date, endpoint, JSON mode, allowed parameters, context tiers, cache read/write retention, premiums and rate basis. Treat the planning table as provisional. No authenticated probes. Preserve existing transport where compatible. Keep unverified combinations identifiable and unavailable with an actionable reason. Never invent support or prices. Never substitute another model or effort automatically.
3. Bind valid choices through CLI, backend validators, route selection, adapter payload and exact resume identity. Maintain old price and enum decoders. Calculate complete request upper bounds with Decimal, adapter/schema overhead, configured maximum output, applicable rate tiers and existing safety margins. Use discounts only with verified usage. Maintain 4,096 Scout, 16,384 Director/Analyst and 8,192 other active stage completion allowances unless the live owner documents a tighter bound.
4. Extend Planner-only preflight to catch impossible configured stages before spending. Distinguish a guaranteed impossibility from a conditional large request. Name the stage, model, allowance, cap, binding resource and explicit remedy. Recheck actual requests at dispatch. Do not shrink output or reasoning automatically.

## Acceptance cases

- Check serialized requests or explicit unavailability for every one of the 20 GPT pairs and both MiMo choices across stages. Include alternate JSON paths, invalid IDs, missing credentials, long contexts, cache writes, stale prices, historical reads and incompatible resume.
- With the §14 illustrative rates, Astra output alone is $0.65536 at 16,384 tokens. Sol at 1.5× output is $0.24576. Both exceed $0.20 before input. Assert zero sends under these fixtures. Test a permitted cheaper request too.

## Verification and handoff

Run the starting tests below and all new cases. Also run the Base and Full checks in the README, including relevant slow cases.

```sh
python -m pytest tests/test_stage_model_choices.py \
  tests/test_model_cache_pricing.py \
  tests/test_v2_phase2_routing.py \
  tests/test_audit_provider_budget.py \
  tests/test_cli_configuration_redaction.py
```

**Cost and elapsed time** — $0 for configuration and preflight. The illustrative 6,000 input and 1,500 output examples cost $0.00135, $0.0135, $0.027 and $0.108 in catalog order. New route latencies remain unknown.

**Hand off** — Give prompts 03 and 06 the catalog, validated pairs, unavailable capabilities, preflight API and price assumptions. Report actual checks, limits, failures and unmeasured items.
