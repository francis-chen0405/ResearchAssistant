"""Bounded scholarly recovery. Every provider call has its own journaled reservation."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from decimal import Decimal
from threading import Lock
from time import monotonic, sleep
from typing import Literal, TypeVar
from urllib.parse import quote, urlsplit
from uuid import uuid5

import httpx

from researchassistant.agents.v3_capture import (
    _unknown_transport,
    capture_location,
    capture_source,
)
from researchassistant.contracts.discovery_v2 import V2WorkIdentity
from researchassistant.contracts.models import MediaTypeProvenance
from researchassistant.contracts.scraping import MappedResponse, ScrapeRequest
from researchassistant.contracts.v3_capture import (
    CapturedDocument,
    CaptureFailure,
    CaptureInput,
)
from researchassistant.contracts.v3_common import (
    IncompatibleRun,
    V3Model,
    digest,
    fingerprint,
)
from researchassistant.contracts.v3_pursuit import Target
from researchassistant.evidence.v3_document import annotate_response as _annotate
from researchassistant.evidence.v3_document import document_access
from researchassistant.providers.acquisition import (
    WigoloAcquisitionAdapter,
    _resolve_host_addresses,
    _validate_public_url,
)
from researchassistant.providers.bounded_network import network_deadline
from researchassistant.providers.llm import V2CancellationRequested
from researchassistant.providers.normalization import NormalizationError, capture_pdf
from researchassistant.providers.public_network import PublicDestinationHTTPTransport
from researchassistant.providers.scraper import ScraperProviderError
from researchassistant.providers.v3_admission import RunBudget, ServiceResult
from researchassistant.providers.v3_budget import (
    Plan,
    ServiceBound,
    Work,
    firecrawl_request_bound,
)
from researchassistant.providers.v3_firecrawl import V3FirecrawlAdapter
from researchassistant.providers.v3_ncbi import (
    MAX_RESPONSE,
    NCBIResponseError,
    endpoint,
    parse_bioc,
    parse_idconv,
    parse_pubmed,
)
from researchassistant.providers.v3_scholarly_locations import (
    OPENALEX_CONTENT_COST_USD,
    ScholarlyIdentityConflict,
    resolve_openalex,
    resolve_unpaywall,
    unpaywall_request,
)
from researchassistant.providers.v3_tei import TEIError, capture_tei

_NCBI_LOCK = Lock()
_NCBI_NEXT = 0.0
_Result = TypeVar("_Result")


class _UncertainAcademicCapture(Exception):
    """Stop this source after a response of uncertain dispatch."""


class _SavedRouteMismatch(Exception):
    """A candidate does not own the next recorded recovery slot."""


def _matches_saved(work: Work, saved: Mapping[str, Work]) -> bool:
    previous = saved.get(work.key)
    return previous is None or previous == work


def _mapped(doc: CapturedDocument, inputs: CaptureInput, source: str, media: str) -> MappedResponse:
    return MappedResponse(
        resolved_url=source,
        original_url=inputs.url,
        content_type=media,
        text=doc.text,
        snapshot_sha256=doc.mapping.text_sha256,
        word_count=doc.word_count,
        truncated=doc.truncated,
        mapping=doc.mapping,
        map_sha256=doc.map_sha256,
        acquisition_version="researchassistant-v3-acquisition-v1",
        provider_name=inputs.provider,
        provider_version=inputs.provider_version,
        media_type_provenance=MediaTypeProvenance(
            verified_media_type=media, verified_source_url=source
        ),
    )


class LookupReceipt(V3Model):
    request_sha256: str
    target: Target
    locations: tuple[dict, ...] = ()


def _lookup_hash(operation: str, target: Target) -> str:
    return digest(
        json.dumps(
            [operation, target.model_dump(mode="json")],
            sort_keys=True,
            separators=(",", ":"),
        )
    )


@dataclass(frozen=True)
class AcademicConfig:
    credentials: Mapping[str, str]

    def get(self, name: str) -> str | None:
        return self.credentials.get(name) or None


class AcademicFlow:
    def __init__(
        self,
        primary: WigoloAcquisitionAdapter,
        config: AcademicConfig | Mapping[str, str] | None = None,
        *,
        credentials: Mapping[str, str] | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self.primary = primary
        self._owns_client = client is None
        if credentials is not None:
            if config is not None:
                raise ValueError("academic credentials supplied twice")
            config = credentials
        self.config = config if isinstance(config, AcademicConfig) else AcademicConfig(config or {})
        self.client = client or httpx.Client(
            transport=PublicDestinationHTTPTransport(
                lambda host: _validate_public_url(
                    f"https://{host}/", resolver=_resolve_host_addresses
                )
            ),
            trust_env=False,
            follow_redirects=False,
        )

    def close(self) -> None:
        if self._owns_client:
            self.client.close()

    def _fetch(
        self,
        url: str,
        params: dict[str, str],
        timeout: float,
        check_cancelled: Callable[[], None] = lambda: None,
    ) -> bytes:
        global _NCBI_NEXT

        def check_before_dispatch() -> None:
            try:
                check_cancelled()
            except V2CancellationRequested as exc:
                raise ScraperProviderError(
                    "cancelled_before_dispatch", "request cancelled"
                ) from exc

        check_before_dispatch()
        if urlsplit(url).hostname in {
            "eutils.ncbi.nlm.nih.gov",
            "www.ncbi.nlm.nih.gov",
            "pmc.ncbi.nlm.nih.gov",
        }:
            # Leave room for existing PubMed discovery while sharing the limit across workers.
            while True:
                check_before_dispatch()
                with _NCBI_LOCK:
                    now = monotonic()
                    wait = _NCBI_NEXT - now
                    if wait <= 0:
                        _NCBI_NEXT = now + 1.01
                        break
                sleep(min(wait, 0.1))
        deadline = monotonic() + timeout
        try:
            with (
                network_deadline(monotonic, deadline),
                self.client.stream(
                    "GET", url, params=params, timeout=timeout, follow_redirects=False
                ) as response,
            ):
                if response.status_code != 200:
                    raise ScraperProviderError(
                        "access_denied"
                        if response.status_code in {401, 403}
                        else "provider_rejected",
                        "scholarly provider rejected request",
                    )
                size = 0
                chunks = []
                for chunk in response.iter_bytes():
                    if monotonic() >= deadline:
                        raise ScraperProviderError("timeout", "scholarly request timed out")
                    size += len(chunk)
                    if size > MAX_RESPONSE:
                        raise ScraperProviderError(
                            "response_too_large", "scholarly response exceeds limit"
                        )
                    chunks.append(chunk)
                return b"".join(chunks)
        except httpx.TimeoutException as exc:
            raise ScraperProviderError("timeout", "scholarly request timed out") from exc
        except httpx.HTTPError as exc:
            raise ScraperProviderError("connection_failure", "scholarly connection failed") from exc

    @staticmethod
    def _work(
        original: Work,
        step: int,
        provider: str,
        request_hash: str,
        cost: Decimal = Decimal(0),
        route: str | None = None,
        *,
        progressive: bool = False,
    ) -> Work:
        if not 0 <= step < 16:
            raise ValueError("academic request exceeds work allowance")
        return Work(
            owner=original.owner,
            round_number=original.round_number,
            index=original.index * 16 + step,
            stage="resolve",
            bound=ServiceBound(
                provider=provider,
                request_sha256=request_hash,
                max_cost_usd=cost,
                basis="configured_upper_bound" if cost else "documented_free",
                route=("academic_v2:" if progressive else "") + (route or provider),
            ),
        )

    @staticmethod
    def _available(budget: RunBudget, provider: str) -> bool:
        return any(
            b.provider == provider and b.max_requests > 0
            for b in budget.run.settings.budgets.acquisition_budgets
        )

    def _lookup(
        self,
        budget: RunBudget,
        original: Work,
        step: int,
        provider: str,
        target: Target,
        url: str,
        params: dict[str, str],
        parse: Callable[[bytes], LookupReceipt],
        request_hash: str,
        *,
        progressive: bool = False,
        saved: Mapping[str, Work] | None = None,
    ) -> LookupReceipt | None:
        work = self._work(
            original,
            step,
            provider,
            request_hash,
            route="ncbi_idconv" if provider == "ncbi" else provider,
            progressive=progressive,
        )
        if saved and not _matches_saved(work, saved):
            raise _SavedRouteMismatch
        from researchassistant.storage.v3_transactions import read_checkpoint

        state = read_checkpoint(budget.path, budget.run.run_id).budget
        for start in state.starts:
            if start.quote.work.key != work.key:
                continue
            if start.quote.work != work:
                raise ValueError("changed scholarly lookup")
            finish = next((f for f in state.finishes if f.physical_id == start.physical_id), None)
            if not finish:
                raise _unknown_transport()
            if finish.state == "completed" and finish.result_json:
                receipt = LookupReceipt.model_validate_json(finish.result_json)
                if receipt.request_sha256 != request_hash:
                    raise ValueError("changed scholarly lookup receipt")
                return receipt
            return None
        decision = budget.choose(
            (Plan(priority="capture", steps=(work,)),),
            plan_id=uuid5(original.owner, f"academic/{original.index}/{step}"),
        )
        if not decision.hold:
            return None

        def send(_: ServiceBound) -> ServiceResult:
            try:
                receipt = parse(self._fetch(url, params, 10, budget.scheduler.check_cancelled))
                return ServiceResult(
                    state="completed",
                    cost_usd=Decimal(0),
                    result_json=receipt.model_dump_json(),
                )
            except ScraperProviderError as exc:
                if exc.code == "cancelled_before_dispatch":
                    return ServiceResult(state="pre_dispatch_failure", cost_usd=Decimal(0))
                if exc.code in {"timeout", "connection_failure"}:
                    return ServiceResult(
                        state="unknown", cost_usd=None, result_json="transport_unknown"
                    )
                return ServiceResult(
                    state="failed",
                    cost_usd=Decimal(0),
                    result_json=exc.code,
                )
            except (NCBIResponseError, ScholarlyIdentityConflict, ValueError) as exc:
                # Single bounded free lookup. Never persist provider bodies or credentials.
                return ServiceResult(
                    state="failed",
                    cost_usd=Decimal(0),
                    result_json="identifier_conflict"
                    if isinstance(exc, ScholarlyIdentityConflict)
                    else "unusable_content",
                )

        result = budget.dispatch_service(work, concrete=lambda: work.bound, send=send)
        return (
            LookupReceipt.model_validate_json(result.result_json)
            if result.state == "completed"
            else None
        )

    def _inputs(
        self,
        original: Work,
        request: ScrapeRequest,
        budget: RunBudget,
        url: str,
        provider: str,
    ) -> CaptureInput:
        base = self.primary.capture_input(request, budget.run.raw_claim)
        return base.model_copy(update={"url": url, "provider": provider, "provider_version": "v1"})

    def _structured(
        self,
        budget: RunBudget,
        original: Work,
        step: int,
        request: ScrapeRequest,
        target: Target,
        original_target: Target,
        kind: Literal["pubmed", "bioc"],
        *,
        progressive: bool = False,
        saved: Mapping[str, Work] | None = None,
    ) -> ServiceResult | None:
        url, params = endpoint(
            target,
            kind,
            api_key=self.config.get("PUBMED_API_KEY"),
            tool=self.config.get("NCBI_TOOL"),
            email=self.config.get("NCBI_EMAIL"),
        )
        source = (
            f"https://pubmed.ncbi.nlm.nih.gov/{target.pmid}/"
            if kind == "pubmed"
            else f"https://pmc.ncbi.nlm.nih.gov/articles/{target.pmcid}/"
        )
        inputs = self._inputs(original, request, budget, source, "ncbi")
        work = self._work(
            original,
            step,
            "ncbi",
            fingerprint(inputs),
            route=kind,
            progressive=progressive,
        )
        if saved and not _matches_saved(work, saved):
            raise _SavedRouteMismatch
        flow = self

        class Adapter:
            def capture(
                self, inputs: CaptureInput, *, check_cancelled: Callable[[], None]
            ) -> MappedResponse:
                body = flow._fetch(url, params, inputs.timeout_seconds, check_cancelled)
                try:
                    parsed = (parse_pubmed if kind == "pubmed" else parse_bioc)(
                        body, target, inputs.policy
                    )
                except NCBIResponseError as exc:
                    reason = (
                        "identifier_conflict"
                        if any(word in str(exc).casefold() for word in ("conflict", "mismatch"))
                        else "unusable_content"
                    )
                    raise ScraperProviderError(reason, "invalid scholarly response") from exc
                if not parsed.document:
                    raise ScraperProviderError("unusable_empty", "no readable scholarly text")
                result = _mapped(parsed.document, inputs, source, "text/plain")
                return _annotate(
                    result,
                    parsed.target,
                    access=parsed.access,
                    version="unknown",
                    route=kind,
                )

        decision = (
            budget.choose(
                (Plan(priority="capture", steps=(work,)),),
                plan_id=uuid5(original.owner, f"academic/{original.index}/{step}"),
            )
            if not self._started(budget, work)
            else True
        )
        if not decision or (decision is not True and not decision.hold):
            return None
        return capture_location(budget, work, inputs, Adapter(), target=original_target)

    @staticmethod
    def _started(budget: RunBudget, work: Work) -> bool:
        from researchassistant.storage.v3_transactions import read_checkpoint

        return any(
            s.quote.work.key == work.key
            for s in read_checkpoint(budget.path, budget.run.run_id).budget.starts
        )

    def capture(
        self,
        budget: RunBudget,
        original: Work,
        request: ScrapeRequest,
        target: Target,
        *,
        fallback: V3FirecrawlAdapter | None = None,
    ) -> ServiceResult:
        try:
            return self._capture(budget, original, request, target, fallback=fallback)
        except _UncertainAcademicCapture:
            return ServiceResult(state="unknown", cost_usd=None)

    def _capture(
        self,
        budget: RunBudget,
        original: Work,
        request: ScrapeRequest,
        target: Target,
        *,
        fallback: V3FirecrawlAdapter | None = None,
    ) -> ServiceResult:
        """Recover one version only, then release the unused primary reservation."""
        from researchassistant.research.v3_academic_accounting import release_replaced
        from researchassistant.storage.v3_transactions import read_checkpoint

        required = {
            "ncbi_idconv": ("NCBI_TOOL", "NCBI_EMAIL"),
            "openalex": ("OPENALEX_API_KEY",),
            "openalex_tei": ("OPENALEX_API_KEY",),
            "openalex_pdf": ("OPENALEX_API_KEY",),
            "unpaywall": ("UNPAYWALL_EMAIL",),
        }
        ledger = read_checkpoint(budget.path, budget.run.run_id).budget
        starts = ledger.starts
        recorded = [s.quote.work for s in starts]
        recorded.extend(q.work for hold in ledger.holds for q in hold.quotes)
        owned_resolutions = []
        for work in recorded:
            if (
                work.stage == "resolve"
                and work.owner == original.owner
                and work.index // 16 == original.index
            ):
                owned_resolutions.append(work)
                route = (work.bound.route or "").removeprefix("academic_v2:")
                if any(not self.config.get(key) for key in required.get(route, ())):
                    raise IncompatibleRun("restore academic credentials used by the saved capture")
        # A saved route fixes the order for its whole recovery. Older journals
        # have unprefixed routes and must replay with the original ordering.
        progressive = (
            all((w.bound.route or "").startswith("academic_v2:") for w in owned_resolutions)
            if owned_resolutions
            else not any(s.quote.work.key == original.key for s in starts)
        )
        saved = {work.key: work for work in owned_resolutions} if progressive else {}

        def accepted(result: ServiceResult | None) -> ServiceResult | None:
            if result and result.capture:
                release_replaced(budget, original, result.capture, self.primary, request)
                return result
            return None

        step = 0
        excerpt: ServiceResult | None = None

        def advance() -> None:
            nonlocal step
            from researchassistant.storage.v3_transactions import read_checkpoint

            key = f"{original.owner}/resolve/{original.index * 16 + step}/1"
            ledger = read_checkpoint(budget.path, budget.run.run_id).budget
            start = next((s for s in ledger.starts if s.quote.work.key == key), None)
            if start:
                finish = next(
                    (f for f in ledger.finishes if f.physical_id == start.physical_id),
                    None,
                )
                if finish and finish.state == "unknown":
                    raise _UncertainAcademicCapture
                step += 1
            if step >= 16:
                raise ValueError("academic request exceeds work allowance")

        def run_saved(
            call: Callable[..., _Result], *args: object, **kwargs: object
        ) -> _Result | None:
            try:
                result = call(*args, **kwargs, progressive=progressive, saved=saved)
            except _SavedRouteMismatch:
                return None
            advance()
            return result

        current = target
        if (
            (current.pmid or current.pmcid or current.doi)
            and not (current.pmid and current.pmcid)
            and self.config.get("NCBI_TOOL")
            and self.config.get("NCBI_EMAIL")
            and self._available(budget, "ncbi")
        ):
            try:
                url, params = endpoint(
                    current,
                    "idconv",
                    tool=self.config.get("NCBI_TOOL"),
                    email=self.config.get("NCBI_EMAIL"),
                )
            except ValueError:
                pass  # Invalid optional contact configuration disables this route.
            else:
                rh = _lookup_hash("ncbi_idconv", current)

                def convert(body: bytes) -> LookupReceipt:
                    return LookupReceipt(request_sha256=rh, target=parse_idconv(body, current))

                found = run_saved(
                    self._lookup,
                    budget,
                    original,
                    step,
                    "ncbi",
                    current,
                    url,
                    params,
                    convert,
                    rh,
                )
                if found:
                    current = found.target
        tried_pmc = bool(current.pmcid)
        if current.pmcid and self._available(budget, "ncbi"):
            result = run_saved(
                self._structured,
                budget,
                original,
                step,
                request,
                current,
                target,
                "bioc",
            )
            if result and result.capture:
                if result.capture.snapshot.mapping.document.access == "full_text":
                    return accepted(result)
                excerpt = result

        identity = None
        if current.doi or current.openalex:
            identity = V2WorkIdentity(
                grouping_key=current.doi or current.openalex,
                doi=current.doi,
                provider_work_id=current.openalex,
                title=current.title,
                publication_year=current.year,
                resolution="verified_identifiers" if current.doi else "provider_identity",
            )
        scholarly = bool(current.doi or current.pmid or current.pmcid or current.openalex)
        original_host = (urlsplit(request.url).hostname or "").lower()
        landing_hosts = {"pubmed.ncbi.nlm.nih.gov", "pmc.ncbi.nlm.nih.gov"}
        identifier_hosts = landing_hosts | {"doi.org", "dx.doi.org", "openalex.org"}
        discovered = [
            {
                "url": url,
                "kind": "pdf"
                if progressive and urlsplit(url).path.lower().endswith(".pdf")
                else "landing",
                "version": "unknown",
                "provider": "discovery",
            }
            for url in current.alternate_urls[:8]
        ]
        kinds = {"tei": 0, "pdf": 1, "landing": 2}
        versions = {"published": 0, "accepted": 1, "submitted": 2, "unknown": 3}

        def ordered(locations: list[dict]) -> list[dict]:
            return sorted(
                locations,
                key=lambda loc: (kinds[loc["kind"]], versions[loc["version"]]),
            )

        def ranked(locations: list[dict]) -> list[dict]:
            # Try free files and repository copies before a keyed content
            # download or a generic landing page.
            return sorted(
                locations,
                key=lambda loc: (
                    (urlsplit(loc["url"]).hostname or "").lower() == "content.openalex.org",
                    {"tei": 0, "pdf": 1, "landing": 2}[loc["kind"]],
                    {"repository": 0, "publisher": 1, "unknown": 2}.get(
                        loc.get("host_type", "unknown"), 2
                    ),
                    versions[loc["version"]],
                ),
            )

        def provider_locations() -> Iterator[dict[str, str]]:
            paid_locations = []
            if (
                identity
                and self.config.get("OPENALEX_API_KEY")
                and self._available(budget, "openalex")
            ):
                identifier = current.openalex or ("https://doi.org/" + current.doi)
                url = "https://api.openalex.org/works/" + quote(identifier, safe="/:")
                params = {"api_key": self.config.get("OPENALEX_API_KEY")}
                rh = _lookup_hash("openalex", current)

                def openalex(body: bytes) -> LookupReceipt:
                    from dataclasses import asdict

                    parsed = resolve_openalex(json.loads(body), identity)
                    return LookupReceipt(
                        request_sha256=rh,
                        target=current,
                        locations=tuple(asdict(loc) for loc in parsed),
                    )

                found = run_saved(
                    self._lookup,
                    budget,
                    original,
                    step,
                    "openalex",
                    current,
                    url,
                    params,
                    openalex,
                    rh,
                )
                if found:
                    locations = (ranked if progressive else ordered)(list(found.locations))
                    if progressive:
                        paid_locations.extend(
                            loc
                            for loc in locations
                            if (urlsplit(loc["url"]).hostname or "").lower()
                            == "content.openalex.org"
                        )
                        locations = [loc for loc in locations if loc not in paid_locations]
                    yield from locations
            if (
                identity
                and current.doi
                and self._available(budget, "unpaywall")
                and (not progressive or free_attempts < 3)
            ):
                route = unpaywall_request(current.doi, self.config.get("UNPAYWALL_EMAIL"))
                if route:
                    url, params = route
                    rh = _lookup_hash("unpaywall", current)

                    def unpaywall(body: bytes) -> LookupReceipt:
                        from dataclasses import asdict

                        parsed = resolve_unpaywall(json.loads(body), identity)
                        return LookupReceipt(
                            request_sha256=rh,
                            target=current,
                            locations=tuple(asdict(loc) for loc in parsed),
                        )

                    found = run_saved(
                        self._lookup,
                        budget,
                        original,
                        step,
                        "unpaywall",
                        current,
                        url,
                        params,
                        unpaywall,
                        rh,
                    )
                    if found:
                        yield from (ranked if progressive else ordered)(list(found.locations))
            yield from paid_locations

        original_location = {
            "url": request.url,
            "kind": "pdf" if urlsplit(request.url).path.lower().endswith(".pdf") else "landing",
            "version": "unknown",
            "provider": "discovery",
        }
        if progressive:

            def candidates() -> Iterator[dict[str, str]]:
                # A discovered article URL can already contain the full text.
                # Stop before paying for metadata when it does.
                if scholarly and original_host not in identifier_hosts:
                    yield original_location
                yield from ranked(discovered)
                yield from provider_locations()
                if scholarly and original_host not in landing_hosts:
                    yield original_location
        else:
            # Preserve the eager order and eight-location limit of saved journals.
            locations = discovered + list(provider_locations())
            locations = ordered(locations)[:8]
            if scholarly and original_host not in landing_hosts:
                locations.append({**original_location, "kind": "landing"})

            def candidates() -> Iterator[dict[str, str]]:
                yield from locations

        seen: set[str] = set()
        seen_locations: set[tuple[str, str, str]] = set()
        free_attempts = 0
        paid_attempts = 0
        original_attempted = False
        for location in candidates():
            url = location["url"]
            if progressive:
                parsed_url = urlsplit(url)
                location_key = (
                    (parsed_url.hostname or "").lower(),
                    parsed_url.path.rstrip("/") or "/",
                    parsed_url.query,
                )
                if location_key in seen_locations:
                    if url == request.url:
                        original_attempted = True
                    continue
                host = location_key[0]
                if host in {"doi.org", "dx.doi.org"} and original_attempted:
                    continue
                if host == "content.openalex.org":
                    if paid_attempts >= 2:
                        continue
                elif free_attempts >= 3 and url != request.url:
                    continue
            if url in seen:
                continue
            host = (urlsplit(url).hostname or "").lower()
            if host in {"pubmed.ncbi.nlm.nih.gov", "pmc.ncbi.nlm.nih.gov"}:
                continue
            if not progressive:
                seen.add(url)
            if host == "content.openalex.org":
                if location["provider"] != "openalex" or location["kind"] not in {
                    "tei",
                    "pdf",
                }:
                    continue
                if not self.config.get("OPENALEX_API_KEY") or not self._available(
                    budget, "openalex_content"
                ):
                    continue
                if progressive:
                    seen_locations.add(location_key)
                seen.add(url)
                inputs = self._inputs(original, request, budget, url, "openalex_content")
                work = self._work(
                    original,
                    step,
                    inputs.provider,
                    fingerprint(inputs),
                    Decimal(OPENALEX_CONTENT_COST_USD),
                    route="openalex_" + location["kind"],
                    progressive=progressive,
                )
                if progressive and not _matches_saved(work, saved):
                    continue
                flow = self

                class ContentAdapter:
                    def capture(
                        self,
                        inputs: CaptureInput,
                        *,
                        check_cancelled: Callable[[], None],
                        flow: AcademicFlow = flow,
                        location: dict[str, str] = location,
                    ) -> MappedResponse:
                        check_cancelled()
                        body = flow._fetch(
                            inputs.url,
                            {"api_key": flow.config.get("OPENALEX_API_KEY")},
                            inputs.timeout_seconds,
                        )
                        check_cancelled()
                        try:
                            if location["kind"] == "tei":
                                doc = capture_tei(body, current, inputs.policy)
                                media = "text/plain"
                            else:
                                if len(body) > inputs.max_pdf_bytes or not body.startswith(
                                    b"%PDF-"
                                ):
                                    raise TEIError("invalid scholarly PDF")
                                doc = capture_pdf(
                                    body,
                                    policy=inputs.policy,
                                    deadline_seconds=inputs.timeout_seconds,
                                    check_cancelled=check_cancelled,
                                )
                                media = "application/pdf"
                        except (NormalizationError, TEIError) as exc:
                            raise ScraperProviderError(
                                "unsupported_content", "invalid scholarly document"
                            ) from exc
                        return _annotate(
                            _mapped(doc, inputs, inputs.url, media),
                            current,
                            access="full_text",
                            version=location["version"],
                            route="openalex_content",
                        )

                if not self._started(budget, work):
                    decision = budget.choose(
                        (Plan(priority="capture", steps=(work,)),),
                        plan_id=uuid5(original.owner, f"academic/{original.index}/{step}"),
                    )
                    if not decision.hold:
                        continue
                paid_attempts += 1
                result = capture_location(budget, work, inputs, ContentAdapter(), target=target)
                if result.capture:
                    return accepted(result)
                advance()
                continue
            if progressive:
                seen_locations.add(location_key)
            seen.add(url)
            alternate = ScrapeRequest(url=url, timeout_seconds=request.timeout_seconds)
            inputs = self.primary.capture_input(alternate, budget.run.raw_claim)
            work = self._work(
                original,
                step,
                inputs.provider,
                fingerprint(inputs),
                route="alternate_" + location["kind"],
                progressive=progressive,
            )
            if progressive and not _matches_saved(work, saved):
                continue
            primary = self.primary

            class Adapter:
                def capture(
                    self,
                    inputs: CaptureInput,
                    *,
                    check_cancelled: Callable[[], None],
                    primary: WigoloAcquisitionAdapter = primary,
                    location: dict[str, str] = location,
                ) -> MappedResponse:
                    response = primary.capture(inputs, check_cancelled=check_cancelled)
                    return _annotate(
                        response,
                        current,
                        access=document_access(response),
                        version=location["version"],
                        route=location["provider"],
                    )

            if not self._started(budget, work):
                decision = budget.choose(
                    (Plan(priority="capture", steps=(work,)),),
                    plan_id=uuid5(original.owner, f"academic/{original.index}/{step}"),
                )
                if not decision.hold:
                    continue
            free_attempts += 1
            result = capture_location(budget, work, inputs, Adapter(), target=target)
            if url == request.url:
                original_attempted = True
            if result.capture:
                if result.capture.snapshot.mapping.document.access == "full_text":
                    return accepted(result)
                if progressive:
                    # Redirects can lead back to a location already captured.
                    # Remember only observed URLs, preserving each receipt's provenance.
                    snapshot = result.capture.snapshot
                    for resolved in (snapshot.source_url, snapshot.canonical_url):
                        if resolved:
                            parsed = urlsplit(resolved)
                            seen_locations.add(
                                (
                                    (parsed.hostname or "").lower(),
                                    parsed.path.rstrip("/") or "/",
                                    parsed.query,
                                )
                            )
                excerpt = excerpt or result
            advance()
            if url == request.url and fallback and result.state == "failed" and result.result_json:
                try:
                    failure = CaptureFailure.model_validate_json(result.result_json)
                except ValueError:
                    continue
                if failure.code in {
                    "authentication_failure",
                    "paywalled",
                    "challenge_blocked",
                    "unusable_browser_check",
                    "unusable_login",
                }:
                    continue
                configured = next(
                    (
                        b
                        for b in budget.run.settings.budgets.acquisition_budgets
                        if b.provider == fallback.config.provider_name
                    ),
                    None,
                )
                if not configured or not configured.max_requests or not configured.max_cost_usd:
                    continue
                alternate = failure.firecrawl_input()
                fallback_work = self._work(
                    original,
                    step,
                    alternate.provider,
                    fingerprint(alternate),
                    firecrawl_request_bound(configured),
                    route="firecrawl",
                    progressive=progressive,
                )
                if progressive and not _matches_saved(fallback_work, saved):
                    continue
                if not self._started(budget, fallback_work):
                    decision = budget.choose(
                        (Plan(priority="capture", steps=(fallback_work,)),),
                        plan_id=uuid5(original.owner, f"academic/{original.index}/{step}"),
                    )
                    if not decision.hold:
                        continue
                result = capture_location(budget, fallback_work, alternate, fallback, target=target)
                if result.capture:
                    if result.capture.snapshot.mapping.document.access == "full_text":
                        return accepted(result)
                    excerpt = excerpt or result
                advance()

        # An abstract is a separate version and is considered only after
        # available full-text locations have been tried.
        if current.pmid and self._available(budget, "ncbi"):
            abstract = run_saved(
                self._structured,
                budget,
                original,
                step,
                request,
                current,
                target,
                "pubmed",
            )
            if abstract and abstract.capture:
                document = abstract.capture.snapshot.mapping.document
                if document.pmcid and not tried_pmc:
                    enriched = Target.model_validate(
                        current.model_copy(update={"pmcid": document.pmcid})
                    )
                    full = run_saved(
                        self._structured,
                        budget,
                        original,
                        step,
                        request,
                        enriched,
                        target,
                        "bioc",
                    )
                    if (
                        full
                        and full.capture
                        and full.capture.snapshot.mapping.document.access == "full_text"
                    ):
                        return accepted(full)
                return accepted(abstract)
        next_key = f"{original.owner}/resolve/{original.index * 16 + step}/1"
        if next_key in saved:
            raise IncompatibleRun("saved academic route no longer matches the target")
        if excerpt:
            return accepted(excerpt)
        if original_attempted:
            return ServiceResult(
                state="failed",
                cost_usd=Decimal(0),
                result_json="scholarly_text_unavailable",
            )

        # PubMed and PMC landing pages contain UI and legal notices. Never use
        # them as a substitute for their identifier-verified structured routes.
        host = (urlsplit(request.url).hostname or "").lower()
        if host in {"pubmed.ncbi.nlm.nih.gov", "pmc.ncbi.nlm.nih.gov"}:
            return ServiceResult(
                state="failed",
                cost_usd=Decimal(0),
                result_json="scholarly_text_unavailable",
            )
        result = capture_source(budget, original, self.primary, request, target=target)
        if result.capture or not fallback:
            return result
        return capture_source(
            budget, original, self.primary, request, fallback=fallback, target=target
        )
