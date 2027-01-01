"""One selected, budgeted graph method at a time. No search fallback here."""

from __future__ import annotations

import base64
import hashlib
import time
from collections.abc import Mapping
from decimal import Decimal
from threading import Lock
from uuid import uuid5

import httpx

from researchassistant.contracts.v3_actions import SourceRef
from researchassistant.contracts.v3_common import fingerprint
from researchassistant.contracts.v3_lookup import (
    CitationTransportFailure,
    Lookup,
    LookupIntent,
    LookupSkip,
    Method,
    ParsedLookup,
    Response,
)
from researchassistant.contracts.v3_pursuit import Lead, Pursuit, Status, Target
from researchassistant.providers.bounded_network import DeadlineHTTPTransport
from researchassistant.providers.discovery_transport import bounded_send
from researchassistant.providers.search import SearchProviderError
from researchassistant.providers.v3_admission import (
    AdmissionDenied,
    RunBudget,
    ServiceResult,
)
from researchassistant.providers.v3_budget import Plan, ServiceBound
from researchassistant.providers.v3_citation_adapters import endpoint
from researchassistant.providers.v3_citations import (
    METHODS,
    choose_method,
    lookup_work,
    normalize_response,
    receipt,
    request_hash,
)
from researchassistant.research.v3_pursuits import freeze_many
from researchassistant.storage import v3_transactions as journal
from researchassistant.storage.v3_pursuits import AliasConflict

_locks = {p: Lock() for p in METHODS}
_ready: dict[str, float] = {}


def _send(
    b: RunBudget,
    intent: LookupIntent,
    credentials: Mapping[str, str],
    client: httpx.Client,
    bound: ServiceBound,
) -> ServiceResult:
    q = intent.lookup
    url, params = endpoint(q)
    key = credentials.get(
        {"pubmed": "PUBMED_API_KEY", "openalex": "OPENALEX_API_KEY"}.get(q.provider, ""),
        "",
    ).strip()
    if key:
        params["api_key"] = key
    try:
        resp = bounded_send(
            client,
            "GET",
            url,
            expected_base_url=url,
            params=params,
            max_response_bytes=262144,
            timeout=12.0,
        )
    except (httpx.HTTPError, SearchProviderError):
        if bound.basis == "documented_free" and bound.max_cost_usd == 0:
            failure = CitationTransportFailure(
                request_sha256=bound.request_sha256, provider=q.provider
            )
            return ServiceResult(
                state="failed",
                cost_usd=Decimal(0),
                result_json=failure.model_dump_json(),
            )
        return ServiceResult(state="unknown")
    if resp.status_code in (429, 503):
        retry = resp.headers.get("retry-after", "")
        b.scheduler.overload(
            "provider:" + q.provider,
            float(retry) if retry.isdigit() and len(retry) < 7 else 0,
        )
    # No request metadata, upstream headers, errors or reflected credentials in the journal.
    body = resp.content if resp.status_code == 200 else b""
    if (
        key
        and key.encode() in body
        or any(
            t in body.lower()
            for t in (
                b"authorization",
                b"api_key",
                b"access_token",
                b"set-cookie",
                b'"abstract"',
            )
        )
    ):
        body = b""
    credits = None
    if q.provider == "openalex":
        count = resp.headers.get("x-ratelimit-credits-used", "")
        if count.isascii() and count.isdigit() and len(count) <= 2:
            credits = int(count)
            if credits > 10:
                return ServiceResult(state="unknown")
    raw = Response(
        credits=credits,
        request_sha256=bound.request_sha256,
        provider=q.provider,
        code=resp.status_code,
        body=base64.b64encode(body).decode(),
        sha256=hashlib.sha256(body).hexdigest(),
    )
    parsed = receipt(intent, raw.model_dump_json())
    fee = Decimal(0) if not bound.max_cost_usd else None
    if credits is not None:
        fee = Decimal(credits) * Decimal("0.0001")
    return ServiceResult(
        state="failed" if parsed.status in {"provider_failure", "rate_limited"} else "completed",
        cost_usd=fee,
        result_json=normalize_response(intent, raw).model_dump_json(),
    )


def lookup(
    b: RunBudget,
    parent: SourceRef,
    seed: Target,
    relation: Method,
    credentials: Mapping[str, str],
    *,
    client: httpx.Client | None = None,
    via: ParsedLookup | None = None,
    fallback: ParsedLookup | None = None,
) -> ParsedLookup | LookupSkip:
    credentials = {
        k: credentials[k] for k in ("OPENALEX_API_KEY", "PUBMED_API_KEY") if k in credentials
    }
    cp = journal.read_checkpoint(b.path, b.run.run_id)
    a = next(a for a in cp.assignments if a.source == parent)

    def skip(status: Status, method: Lookup | None = None) -> LookupSkip:
        item = LookupSkip(
            parent=parent,
            relation=relation,
            provider=method.provider if method else None,
            status=status,
        )
        journal.append(b.path, b.run, item, b.clock())
        return item

    if fallback and (
        fallback not in cp.lookups
        or fallback.status not in {"provider_failure", "rate_limited"}
        or fallback.intent.parent != parent
        or fallback.intent.lookup.seed != seed
        or fallback.intent.lookup.relation != relation
    ):
        raise ValueError("fallback needs a known failed method")
    if via and via not in cp.lookups:
        raise ValueError("unowned resolution")
    q = choose_method(
        b.run.settings,
        seed,
        relation,
        credentials,
        exclude=(fallback.intent.lookup.provider,) if fallback else (),
    )
    if isinstance(q, str):
        return skip(q)
    intent = LookupIntent(
        parent=parent,
        round_number=a.round_number,
        lookup=q,
        via=fingerprint(via.intent) if via else None,
        request_sha256=request_hash(q),
    )
    work = lookup_work(intent)
    existing = next(
        (i for i in cp.lookups if isinstance(i, LookupIntent) and i.owner == intent.owner),
        None,
    )
    if existing and existing != intent:
        return skip("duplicate", q)
    if not existing:
        with journal.budget_transaction(b.path, b.run) as (conn, r):
            parent_key = r.visits.aliases["source:" + str(parent.source_id)]
            reason = None
            kind = "trace" if relation == "exact" and not via else "citation"
            used = sum(k == parent_key and t == kind for k, t, _ in r.visits.debits)
            if used >= (2 if kind == "trace" else 3):
                reason = "quota"
            elif r.visits.depth[parent_key] > 0:
                reason = "depth"
            elif (
                q.relation != "exact"
                and parent_key not in r.visits.seeds
                and len(r.visits.seeds) >= 6
            ):
                reason = "quota"
            elif (
                q.relation == "exact"
                and not via
                and not b.run.settings.expansion_permissions.original_source_tracing_enabled
            ):
                reason = "disabled"
            elif "Stopping" in r.events:
                reason = "interrupted"
            if not reason:
                journal.publish(conn, r, intent, b.clock())
        if reason:
            return skip(reason, q)
    start = next((s for s in cp.budget.starts if s.quote.work.key == work.key), None)
    if start:
        done = next((f for f in cp.budget.finishes if f.physical_id == start.physical_id), None)
        if not done or done.state == "unknown" or not done.result_json:
            return skip("interrupted", q)
        value = done.result_json
    else:
        try:
            choice = b.choose(
                (Plan(priority="citation", steps=(work,)),),
                plan_id=uuid5(intent.owner, "hold"),
            )
            if not choice.hold:
                return skip("budget", q)

            def send(bound: ServiceBound) -> ServiceResult:
                if client is not None:
                    return _send(b, intent, credentials, client, bound)
                with httpx.Client(transport=DeadlineHTTPTransport(), trust_env=False) as owned:
                    return _send(b, intent, credentials, owned, bound)

            with _locks[q.provider]:
                while (delay := _ready.get(q.provider, 0) - time.monotonic()) > 0:
                    b.scheduler.check_cancelled()
                    time.sleep(min(0.1, delay))
                try:
                    result = b.dispatch_service(work, concrete=lambda: work.bound, send=send)
                finally:
                    _ready[q.provider] = time.monotonic() + METHODS[q.provider].interval
            if not result.result_json:
                return skip("interrupted", q)
            value = result.result_json
        except AdmissionDenied as error:
            return skip(
                "interrupted" if error.reason.reason == "unknown_outcome" else "budget",
                q,
            )
    parsed = receipt(intent, value)
    journal.append(b.path, b.run, parsed, b.clock())
    return parsed


def accept(b: RunBudget, parsed: ParsedLookup) -> tuple[Pursuit, ...]:
    cp = journal.read_checkpoint(b.path, b.run.run_id)
    if parsed not in cp.lookups:
        raise ValueError("unowned lookup receipt")
    intent = parsed.intent
    origin = next(
        (
            v
            for v in cp.lookups
            if isinstance(v, ParsedLookup) and fingerprint(v.intent) == intent.via
        ),
        parsed,
    )
    relation = origin.intent.lookup.relation

    def relevance(t: Target) -> float:
        terms = set(b.run.raw_claim.casefold().split())
        return len(terms.intersection((t.title or "").casefold().split())) / max(len(terms), 1)

    ordered = sorted(parsed.targets, key=lambda t: (-relevance(t), t.aliases))
    return freeze_many(
        b,
        tuple(
            Lead(
                parent=intent.parent,
                target=t,
                relation="original" if relation == "exact" else relation,
                lookup_id=fingerprint(intent),
                score=relevance(t) if t.title else None,
            )
            for t in ordered
        ),
    )


def resolve_links(
    b: RunBudget,
    parsed: ParsedLookup,
    credentials: Mapping[str, str],
    *,
    client: httpx.Client | None = None,
) -> tuple[Pursuit, ...]:
    """Resolve at most the remaining shortlist of native IDs, never the entire bibliography."""
    if parsed not in journal.read_checkpoint(b.path, b.run.run_id).lookups:
        raise ValueError("unowned lookup")
    results = list(accept(b, parsed))
    if parsed.intent.lookup.relation == "exact":
        return tuple(results)
    pending = [p for p in results if p.status == "missing_identity" and p.target.openalex]
    for p in pending[:3]:
        with journal.budget_transaction(b.path, b.run) as (conn, r):
            key = r.visits.aliases["source:" + str(p.parent.source_id)]
            if sum(k == key and kind == "citation" for k, kind, _ in r.visits.debits) >= 3:
                break
            try:
                known = r.visits.resolve(p.target)
            except AliasConflict:
                journal.publish(
                    conn,
                    r,
                    LookupSkip(
                        parent=p.parent,
                        relation=parsed.intent.lookup.relation,
                        target=p.target,
                        status="alias_conflict",
                    ),
                    b.clock(),
                )
                continue
            if known:
                continue
        exact = lookup(b, p.parent, p.target, "exact", credentials, via=parsed, client=client)
        if isinstance(exact, ParsedLookup):
            results.extend(accept(b, exact))
        elif exact.status in {"budget", "interrupted"}:
            break
    return tuple(results)


def expand(
    b: RunBudget,
    parent: SourceRef,
    relation: Method,
    credentials: Mapping[str, str],
    *,
    client: httpx.Client | None = None,
) -> tuple[Pursuit, ...]:
    """Use current local leads first. Only a nominated, owned seed can open a graph."""
    from researchassistant.contracts.v3_evidence import Admission
    from researchassistant.evidence.v3_references import qualifies
    from researchassistant.research.v3_pursuits import investigate

    if relation == "exact":
        raise ValueError("exact traces require a specific original pointer")
    local = investigate(b, parent.source_id)
    cp = journal.read_checkpoint(b.path, b.run.run_id)
    assignment = next(a for a in cp.assignments if a.source == parent)

    def stop(reason: Status) -> tuple[Pursuit, ...]:
        journal.append(
            b.path,
            b.run,
            LookupSkip(parent=parent, relation=relation, status=reason),
            b.clock(),
        )
        return local

    if not b.run.settings.expansion_permissions.citation_enabled:
        return stop("disabled")
    if sum(p.parent == parent and p.debit and p.relation != "original" for p in cp.pursuits) >= 3:
        return stop("quota")
    if relation == "cited" and any(p.relation == "cited" and p.action for p in local):
        return local
    seed = Target(url=assignment.snapshot.source_url)
    urls = {
        assignment.snapshot.source_url,
        assignment.snapshot.original_url,
        assignment.snapshot.canonical_url,
    }
    if parent.work_id.startswith(("openalex:", "doi:", "pmid:", "pmcid:")):
        field, value = parent.work_id.split(":", 1)
        seed = Target(**{field: value})
    for plan in cp.discovery:
        for item, target in plan.targets:
            if plan.owner not in assignment.origin_ids and not any(
                key == item and context.query_id in assignment.origin_ids
                for key, context in plan.query_context
            ):
                continue
            if target.url in urls and any(item in batch for batch in plan.batches):
                seed = target
    admitted = tuple(
        i
        for s in cp.settlements
        if s.group.source == parent
        for i in s.items
        if isinstance(i, Admission)
    )
    if not (seed.doi or seed.openalex or seed.pmid or seed.pmcid or seed.semantic_scholar):
        return stop("missing_identity")
    if not (
        any(p.relation == "cited" and p.debit for p in local)
        or qualifies(admitted, actionable=True, identifiable_references=bool(local))
    ):
        return stop("no_useful_reference")
    parsed = lookup(b, parent, seed, relation, credentials, client=client)
    if not isinstance(parsed, ParsedLookup):
        return local
    return local + resolve_links(b, parsed, credentials, client=client)
