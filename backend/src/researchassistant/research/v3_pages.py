"""Owned, journaled physical discovery pages for the inactive V3 path."""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

import httpx

from researchassistant.common.money import parse_exact_usd
from researchassistant.contracts.model_contracts import DiscoveryProvider
from researchassistant.contracts.search import (
    SearchRequest,
    SearchResponse,
    SearchResult,
)
from researchassistant.contracts.v3_actions import Action
from researchassistant.contracts.v3_common import digest, fingerprint
from researchassistant.contracts.v3_discovery import NormalizedPage
from researchassistant.contracts.v3_excerpts import ExcerptReceipt
from researchassistant.providers.discovery_transport import (
    RequestKind,
    observe_physical_requests,
)
from researchassistant.providers.query_prices import request_cost
from researchassistant.providers.search import (
    SearchFailureCode,
    SearchProviderError,
    page_parameters,
)
from researchassistant.providers.v3_admission import RunBudget, ServiceResult
from researchassistant.providers.v3_budget import ServiceBound, Work
from researchassistant.providers.v3_excerpts import (
    optional_request_fields,
    parse_excerpts,
)
from researchassistant.providers.v3_page_bindings import physical_results_digest
from researchassistant.storage.v3_transactions import append, read_checkpoint


class PageAdapter(Protocol):
    def search(self, request: SearchRequest) -> SearchResponse: ...


def _failure_code(exc: Exception) -> SearchFailureCode:
    if isinstance(exc, SearchProviderError):
        return exc.code
    if isinstance(exc, httpx.TimeoutException):
        return SearchFailureCode.TIMEOUT
    return SearchFailureCode.CONNECTION


@dataclass(frozen=True, slots=True)
class PageMetadata:
    results: tuple[SearchResult, ...]
    next_cursor: str | None
    provider_name: str
    provider_version: str
    adapter_version: str


@dataclass(frozen=True, slots=True)
class PageResult:
    action: Action
    response: PageMetadata
    receipts: tuple[ExcerptReceipt, ...]


def ordered_pages(requests: Sequence[SearchRequest]) -> tuple[SearchRequest, ...]:
    """Visit every eligible first page before any deeper page, preserving input order."""
    keys = [
        (
            r.provider,
            r.compiled_query.fingerprint if r.compiled_query else None,
            r.page_number,
        )
        for r in requests
    ]
    if len(set(keys)) != len(keys):
        raise ValueError("duplicate discovery page")
    seen = set()
    first = []
    rest = []
    for request in sorted(requests, key=lambda r: r.page_number):
        if request.page_number == 1 and request.provider not in seen:
            first.append(request)
            seen.add(request.provider)
        else:
            rest.append(request)
    return tuple(first + rest)


def execute_pages(
    budget: RunBudget,
    jobs: Sequence[tuple[Action, SearchRequest, PageAdapter]],
) -> Iterator[PageResult]:
    """Yield each authorized page immediately for rolling Scout and capture."""
    owners = {id(request): (action, adapter) for action, request, adapter in jobs}
    for request in ordered_pages(tuple(request for _, request, _ in jobs)):
        action, adapter = owners[id(request)]
        yield execute_page(budget, action, request, adapter)


def _flag(budget: RunBudget, provider: str, field: str) -> bool:
    return any(
        s.name == f"discovery.{provider}.{field}" and s.value is True
        for s in budget.run.settings.ranking
    )


def _extras(budget: RunBudget, provider: str) -> dict[str, object]:
    fields = optional_request_fields(
        provider,
        enabled=_flag(budget, provider, "extras"),
        capability_verified=_flag(budget, provider, "capability_verified"),
        price_verified=_flag(budget, provider, "price_verified"),
    )
    if provider == "exa" and _flag(budget, provider, "exclusions_v1"):
        from researchassistant.providers.exa import DEFAULT_EXCLUDED_DOMAINS

        fields["excludeDomains"] = list(DEFAULT_EXCLUDED_DOMAINS)
    return fields


def page_work(
    budget: RunBudget,
    action: Action,
    request: SearchRequest,
    kind: RequestKind = "primary",
) -> Work:
    """Build the provider hold; the concrete physical hash is repriced on dispatch."""
    # Verified standard Search fields have no separate Contents charge.
    price = request_cost(request.provider, request.limit)
    planned = [
        request.model_dump(mode="json"),
        kind,
        _extras(budget, request.provider.value),
    ]
    bound = ServiceBound(
        provider=request.provider.value,
        request_sha256=digest(json.dumps(planned, sort_keys=True, separators=(",", ":"))),
        max_cost_usd=price,
        basis="documented_free" if price == 0 else "configured_upper_bound",
        depth=request.limit,
    )
    return Work(
        owner=action.action_id,
        stage="page",
        round_number=action.round_number,
        index=(request.page_number - 1) * 2 + (kind == "metadata"),
        bound=bound,
    )


class _Observer:
    def __init__(
        self,
        budget: RunBudget,
        action: Action,
        request: SearchRequest,
        guard: Callable[[], None] | None,
    ) -> None:
        self.guard = guard
        self.budget = budget
        self.action = action
        self.page = request
        self.retention = _flag(budget, request.provider.value, "storage")
        self.observed = False
        self.receipts: list[ExcerptReceipt] = []
        self.ids: tuple[str, ...] = ()

    def optional_fields(self, request: SearchRequest) -> dict[str, object]:
        if request != self.page:
            raise ValueError("optional fields differ from owned page")
        return _extras(self.budget, request.provider.value)

    def request(
        self,
        request: SearchRequest,
        parameters: Mapping[str, str | int | bool],
        send: Callable[[], httpx.Response],
        *,
        request_kind: RequestKind,
        before_reservation: Callable[[Callable[[], bool] | None], None] | None = None,
    ) -> httpx.Response:
        if request != self.page:
            raise ValueError("physical request differs from owned page")
        expected = page_parameters(request)
        extras = self.optional_fields(request)
        expected.update(
            {
                k: json.dumps(v, sort_keys=True, separators=(",", ":"))
                if isinstance(v, (dict, list))
                else v
                for k, v in extras.items()
            }
        )
        if request_kind == "metadata":
            if request.provider is not DiscoveryProvider.PUBMED or not self.ids:
                raise ValueError("metadata request lacks owned PubMed identifiers")
            expected = {"db": "pubmed", "id": ",".join(self.ids), "retmode": "json"}
        if dict(parameters) != expected or any(
            type(parameters[k]) is not type(v) for k, v in expected.items()
        ):
            raise ValueError("physical parameters differ from compiled page")
        identity = json.dumps(
            {
                "version": "v3-page-physical-v1",
                "request": request.model_dump(mode="json"),
                "kind": request_kind,
                "parameters": dict(parameters),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        planned = page_work(self.budget, self.action, request, request_kind)
        bound = planned.bound.model_copy(update={"request_sha256": digest(identity)})
        if not isinstance(bound, ServiceBound):
            raise ValueError("page requires a physical service bound")
        price = bound.max_cost_usd
        work = planned.model_copy(update={"bound": bound})
        checkpoint = read_checkpoint(self.budget.path, self.budget.run.run_id)
        found = next((s for s in checkpoint.budget.starts if s.quote.work.key == work.key), None)
        response: httpx.Response
        has_excerpts = request.provider is not DiscoveryProvider.ARXIV and (
            request.provider is not DiscoveryProvider.PUBMED or request_kind == "metadata"
        )

        def parse(result: httpx.Response, *, parser_version: str | None = None) -> ExcerptReceipt:
            return parse_excerpts(
                request.provider.value,
                result.content,
                query=request.query_text,
                lane=self.action.direction.value,
                depth=request.limit,
                include_extras=bool(extras.get("contents") or extras.get("extra_snippets")),
                provider_failed=not 200 <= result.status_code < 300,
                preserve_highlights=(
                    parser_version == "discovery-excerpts-v2"
                    if parser_version is not None
                    else any(
                        s.name == "scout.claim_fit_v1" and s.value is True
                        for s in self.budget.run.settings.ranking
                    )
                ),
            )

        if found:
            if found.quote.work != work:
                raise ValueError("changed physical page")
            finish = next(
                (f for f in checkpoint.budget.finishes if f.physical_id == found.physical_id),
                None,
            )
            if finish is None or finish.state == "unknown":
                # The coordinator checks the durable ledger before closing the
                # action. An unresolved physical call must never be repeated.
                raise SearchProviderError("Discovery request outcome is unresolved")
            if finish.state != "completed" or not self.retention:
                # A settled page without retained bytes cannot be reconstructed.
                # Do not close an action while its assigned children still need
                # the source worker to drain them.
                if any(
                    self.action.action_id in a.origin_ids
                    and a.source.source_id not in checkpoint.completed_sources
                    for a in checkpoint.assignments
                ):
                    raise ValueError("unretained page has unfinished source work")
                raise SearchProviderError("Discovery response was not retained")
            if not finish.result_json:
                raise ValueError("completed page lacks its receipt")
            saved = json.loads(finish.result_json)
            if saved.get("version") != "v3-page-physical-v1" or not isinstance(
                saved.get("body"), str
            ):
                raise ValueError("page has no retained bytes")
            raw = base64.b64decode(saved["body"], validate=True)
            if hashlib.sha256(raw).hexdigest() != saved.get("sha256"):
                raise ValueError("retained page hash mismatch")
            response = httpx.Response(saved["status"], content=raw)
            if has_excerpts:
                receipt = parse(response, parser_version=saved["parser_version"])
                if (receipt.status, receipt.parser_version) != (
                    saved["parser_status"],
                    saved["parser_version"],
                ):
                    raise ValueError("different parser receipt on replay")
                self.receipts.append(receipt)
        else:
            if before_reservation:

                def cancelled() -> bool:
                    self.budget.scheduler.check_cancelled()
                    return False

                before_reservation(cancelled)
            held: list[httpx.Response] = []
            errors: list[Exception] = []

            def transport(_: ServiceBound) -> ServiceResult:
                try:
                    result = send()
                except (
                    httpx.ConnectError,
                    httpx.ConnectTimeout,
                    httpx.PoolTimeout,
                ) as exc:
                    errors.append(exc)
                    return ServiceResult(state="pre_dispatch_failure", cost_usd=Decimal(0))
                except (httpx.HTTPError, SearchProviderError) as exc:
                    errors.append(exc)
                    if bound.basis == "documented_free" and price == 0:
                        # Free searches have no financial exposure. Store only
                        # the category so independent providers can continue.
                        return ServiceResult(
                            state="failed",
                            cost_usd=Decimal(0),
                            result_json=json.dumps(
                                {
                                    "version": "v3-free-search-failure-v1",
                                    "code": _failure_code(exc).value,
                                },
                                sort_keys=True,
                            ),
                        )
                    # A paid request may have incurred a charge.
                    return ServiceResult(state="unknown")
                held.append(result)
                raw = result.content
                record = {
                    "version": "v3-page-physical-v1",
                    "status": result.status_code,
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "provider": request.provider.value,
                    "query": request.query_text,
                    "lane": self.action.direction.value,
                    "depth": request.limit,
                    "parameters": dict(parameters),
                    "parser_version": "discovery-excerpts-v1",
                    "parser_status": "not_applicable",
                }
                if _flag(self.budget, request.provider.value, "normalized_v1") and (
                    request.provider is not DiscoveryProvider.PUBMED or request_kind == "metadata"
                ):
                    # A digest of the actual normalized results prevents a later
                    # checkpoint from substituting URLs or metadata for this response.
                    record["version"] = "v3-page-physical-v2"
                    record["results_sha256_v1"] = physical_results_digest(
                        request, raw, pubmed_ids=self.ids
                    )
                if record["version"] == "v3-page-physical-v2":
                    record["excerpts_sha256_v1"] = None
                usable = None
                if has_excerpts:
                    receipt = parse(result)
                    self.receipts.append(receipt)
                    record["parser_version"] = receipt.parser_version
                    record["parser_status"] = receipt.status
                    if record["version"] == "v3-page-physical-v2":
                        record["excerpts_sha256_v1"] = fingerprint(receipt)
                    if receipt.status in {"ok", "empty"}:
                        usable = len(receipt.records)
                    if request.provider in {
                        DiscoveryProvider.BRAVE,
                        DiscoveryProvider.EXA,
                    }:
                        record["extra_status"] = (
                            "metadata_only"
                            if not (extras.get("contents") or extras.get("extra_snippets"))
                            else "present"
                            if any(r.extras for r in receipt.records)
                            else "absent"
                        )
                actual = Decimal(0) if price == 0 else None
                record["optional_premium_usd"] = "0"
                if request.provider in {
                    DiscoveryProvider.EXA,
                    DiscoveryProvider.OPENALEX,
                }:
                    try:
                        body = json.loads(raw, parse_float=Decimal)
                        reported = parse_exact_usd(
                            body["costDollars"]["total"]
                            if request.provider is DiscoveryProvider.EXA
                            else body["meta"]["cost_usd"]
                        )
                        if reported > price or reported.as_tuple().exponent < -24:
                            record["unexpected_charge"] = str(reported)
                            return ServiceResult(state="unknown", result_json=json.dumps(record))
                        actual = reported
                    except (ValueError, KeyError, TypeError, RecursionError):
                        pass
                if self.retention:
                    record["body"] = base64.b64encode(raw).decode("ascii")
                return ServiceResult(
                    state="completed" if 200 <= result.status_code < 300 else "failed",
                    cost_usd=actual,
                    usable_results=usable,
                    result_json=json.dumps(record, sort_keys=True, separators=(",", ":")),
                )

            def concrete() -> ServiceBound:
                if self.guard:
                    self.guard()
                return bound

            outcome = self.budget.dispatch_service(work, concrete=concrete, send=transport)
            if outcome.state == "unknown":
                if errors:
                    raise errors[0]
                # Preserve the unknown receipt. The coordinator handles provider
                # failures by checking that receipt before deciding whether any
                # further work may be admitted.
                raise SearchProviderError(
                    SearchFailureCode.PERMANENT_FAILURE,
                    "provider charge outside verified bound",
                )
            if errors:
                if isinstance(errors[0], httpx.HTTPError):
                    raise SearchProviderError(
                        _failure_code(errors[0]),
                        "Discovery transport failed",
                        retryable=True,
                    ) from errors[0]
                raise errors[0]
            response = held[0]
        if request.provider is DiscoveryProvider.PUBMED and request_kind == "primary":
            try:
                ids = response.json()["esearchresult"]["idlist"]
                if (
                    isinstance(ids, list)
                    and len(ids) <= request.limit
                    and all(
                        isinstance(x, str) and x.isascii() and x.isdecimal() and len(x) <= 20
                        for x in ids
                    )
                ):
                    self.ids = tuple(ids)
            except (ValueError, KeyError, TypeError):
                pass
        self.observed = True
        return response


def execute_page(
    budget: RunBudget,
    action: Action,
    request: SearchRequest,
    adapter: PageAdapter,
    *,
    guard: Callable[[], None] | None = None,
) -> PageResult:
    """Execute or replay a compiled page with one durable entry per physical request."""
    # Snapshot the legacy mutable request before authorizing its transport.
    request = type(request).model_validate_json(request.model_dump_json())
    compiled = request.compiled_query
    checkpoint = read_checkpoint(budget.path, budget.run.run_id)
    if (
        compiled is None
        or checkpoint.identity != budget.run
        or action not in checkpoint.history.actions
        or action.run != budget.run.ref
        or action.kind != "search"
        or action.input_sha256 != fingerprint(compiled)
        or request.run_id != budget.run.run_id
        or compiled.conceptual_query.round_number != action.round_number
        or compiled.conceptual_query.direction != action.direction
    ):
        raise ValueError("page lacks matching registered search action")
    budget.run.settings.directions.require_permitted(action.direction)
    if not any(
        p.provider == request.provider.value and p.enabled for p in budget.run.settings.providers
    ):
        raise ValueError("discovery provider is disabled")
    if request.page_offset + request.limit > compiled.effective_depth:
        raise ValueError("page exceeds remaining compiled depth")
    if (
        request.provider is DiscoveryProvider.EXA
        and request.limit > 25
        and not _flag(budget, "exa", "extended_depth_verified")
    ):
        raise ValueError("Exa depth above 25 requires verified entitlement")
    if request.page_number > 1:
        previous_index = (request.page_number - 2) * 2
        previous = next(
            (
                s
                for s in checkpoint.budget.starts
                if s.quote.work.stage == "page"
                and s.quote.work.owner == action.action_id
                and s.quote.work.index == previous_index
            ),
            None,
        )
        if not previous or not any(
            f.physical_id == previous.physical_id and f.state == "completed"
            for f in checkpoint.budget.finishes
        ):
            raise ValueError("deeper page lacks completed prior page")
    normalized = _flag(budget, request.provider.value, "normalized_v1")
    if normalized:
        saved = next(
            (
                p
                for p in checkpoint.pages
                if p.owner == action.action_id and p.number == request.page_number
            ),
            None,
        )
        if saved:
            if saved.request_sha256 != fingerprint(request):
                raise ValueError("normalized discovery request changed")
            return PageResult(
                action,
                PageMetadata(
                    saved.results,
                    saved.next_cursor,
                    saved.provider_name,
                    saved.provider_version,
                    saved.adapter_version,
                ),
                saved.receipts,
            )
        # An interrupted parse can leave a settled charge without a usable page.
        # Close this action as a service failure and let other owned work drain.
        # Never retry the physical call or interpret a missing page as empty.
        if any(
            start.quote.work.stage == "page"
            and start.quote.work.owner == action.action_id
            and start.quote.work.index // 2 == request.page_number - 1
            for start in checkpoint.budget.starts
        ):
            raise SearchProviderError("Discovery response was unavailable after interruption")
    observer = _Observer(budget, action, request, guard)
    with observe_physical_requests(observer):
        response = adapter.search(request)
    if not observer.observed:
        raise ValueError("adapter bypassed physical page accounting")
    if normalized:
        # Reuse the exact parsed records. A crash before this checkpoint must
        # fail closed at the physical receipt, never repeat the provider call.
        ledger = read_checkpoint(budget.path, budget.run.run_id).budget
        calls = sorted(
            (
                s
                for s in ledger.starts
                if s.quote.work.stage == "page"
                and s.quote.work.owner == action.action_id
                and s.quote.work.index // 2 == request.page_number - 1
            ),
            key=lambda s: s.quote.work.index,
        )
        finishes = {f.physical_id: f for f in ledger.finishes}
        page = NormalizedPage(
            run=budget.run.ref,
            owner=action.action_id,
            number=request.page_number,
            request_sha256=fingerprint(request),
            finishes=tuple(fingerprint(finishes[s.physical_id]) for s in calls),
            results=tuple(response.results),
            next_cursor=response.next_cursor,
            provider_name=response.provider_name,
            provider_version=response.provider_version,
            adapter_version=response.adapter_version,
            receipts=tuple(observer.receipts),
        )
        append(budget.path, budget.run, page, budget.clock())
    return PageResult(
        action,
        PageMetadata(
            tuple(response.results),
            response.next_cursor,
            response.provider_name,
            response.provider_version,
            response.adapter_version,
        ),
        tuple(observer.receipts),
    )
