# Phase 06 offline custody and comparison

Run the synthetic fixture and engineering checks with

```sh
.venv/bin/python -m evaluations.v3_phase06 --output /tmp/ra-phase06-report
```

The destination must be new. The runner writes JSON and Markdown. Synthetic
fixtures cannot establish human-rated quality. See
`v3-phase06-diagnostics.md` for optional diagnostic input.

## Private comparisons

An independent custodian must allocate the 66 cases in protocol order, check
novelty and assignments, and sign the canonical panel seal before unblinding.
The custodian must separately verify both build identities, controls, raw
receipts, actual service exposure, independent reviewer identities and
blinding. Sign the complete canonical arm payload after observations and
judgments are frozen. Obtain the trusted public key and SHA-256 digests
independently of the input directory. A signature alone cannot establish the
authenticity of observations or reviewers.

Keep private files outside the checkout and version control. The directory
contains `panel.json`, `panel.sig`, `arms.json` and `arms.sig`. Signatures
use detached SHA-256 RSA as supported by `openssl dgst -sha256 -verify`.
The panel signature covers the exact bytes returned by
`seal(cases, origin="human_judgment")`. The arm signature covers
`arm_bytes((v2, v3))`. Panel JSON is an ordered array with `slot` (Slot
dataclass fields), `claim` (exact original text), and `review` (base64
of the signed independent review record). Arms JSON is the canonical array
returned by `arm_bytes`, using the dataclasses in `v3_comparison_v2`,
`v3_scoring_v2`, `v3_quality_axes_v1` and `v3_protocol`. The test
`test_signed_private_loader_with_ephemeral_custody` demonstrates serialization
and signing with simulated inputs only.

```sh
.venv/bin/python -m evaluations.v3_phase06 \
  --private /private/path/to/input \
  --panel-sha256 TRUSTED_PANEL_DIGEST --arms-sha256 TRUSTED_ARMS_DIGEST \
  --public-key /independent/path/custodian-public.pem \
  --output /private/path/to/new-report
```

The loader verifies the panel before loading either arm and verifies the
complete arm payload before scoring. Receipts bind exact claim hashes,
directions, display order, meters, settings, text and judgments. The V2
code identity must be the frozen commit and V3 must match
`production_identity()`. Both arms must match frozen controls and four/six
round limits. Set build, provenance and spending-control flags only after
independent verification. Unmatched routes or optional services make the
primary comparison ineligible. Raw transport receipts and effective provider
permissions require custodian verification. Hashes bind records without
independently validating transport activity.

For every displayed finding and source, preserve statement, citation, quote,
locator and context. Generate blinded packets with `review_packets` using a
private random key and distinct arm domains. Assign the opaque IDs to the
corresponding private ReviewText records. Shuffle combined packets before
distribution. Keep the lookup and key private. Reviewers must be independent
humans and must not see arm, rank or system identity. Record individual axis
votes, disagreements and any independent blinded adjudication. Index
FindingAxes by original source and finding positions and WorkAxes by direction
and displayed position. Source qualification and source quality are separate
judgments. Missing judgments remain unknown. Include claim-level abstention and
confident-conclusion judgments in QualityRecord. The signed payload binds packet
IDs and text to position-indexed records. The custodian must verify that votes
actually came from reviewers who saw those packets.

Meter `provider_calls` contains search-provider counts subject to frozen
search caps. `service_calls` separately records acquisition and metadata
services such as Wigolo and Crossref. Use null for unmeasured inventories and
an empty array only for verified zero calls. Record actual model tokens and
physical calls, realized model and external USD, outstanding reservations,
estimated Firecrawl exposure, promotional credits and missing fees in
`limitations` as appropriate. Estimates, missing fees and unmeasured calls
block a matched-spend verdict. Model ceilings and external provider caps are
checked separately.

Record `provider_access` with `permissions` and `availability`. The frozen
required services are serpsearch, exa, openalex, crossref, wigolo and openai.
Availability is a mapping from service name to true, false or null. Missing or
unavailable access blocks the matched verdict. Each case's `timings` entry can
contain a `runs` array following the diagnostic timing schema, with a shared
`repeat_id` for each paired repeat. Include cold/warm condition, host, build,
comparison identity, order, settlement and drain, and first useful time.
Missing timings remain untested. The report retains held-out pairs and spend.
