"""Bounded Firecrawl conversion of independently verified public HTML."""

from collections.abc import Callable
from time import monotonic

from researchassistant.contracts.scraping import MappedResponse, ScrapeRequest
from researchassistant.contracts.v3_capture import CaptureInput
from researchassistant.providers.acquisition import (
    AcquisitionFailureCode,
    WigoloAcquisitionAdapter,
)
from researchassistant.providers.config import FirecrawlConfig
from researchassistant.providers.firecrawl import (
    FirecrawlAcquisitionAdapter,
    FirecrawlPreDispatchError,
)
from researchassistant.providers.normalization import NormalizationError
from researchassistant.providers.scraper import (
    ScraperProviderError,
    ScraperTimeoutError,
)
from researchassistant.providers.v3_web import capture_web


class V3FirecrawlAdapter:
    def __init__(
        self,
        primary: WigoloAcquisitionAdapter,
        firecrawl: FirecrawlAcquisitionAdapter,
        config: FirecrawlConfig,
    ) -> None:
        if not config.api_key.get_secret_value().strip() or firecrawl._config != config:
            raise ValueError("Firecrawl requires matching configured credentials")
        self.primary = primary
        self.firecrawl = firecrawl
        self.config = config

    def capture(
        self, request: CaptureInput, *, check_cancelled: Callable[[], None]
    ) -> MappedResponse:
        if (
            request.provider != self.config.provider_name
            or request.provider_version != self.config.provider_version
        ):
            raise ValueError("Firecrawl capture route changed")
        deadline = monotonic() + request.timeout_seconds
        check_cancelled()
        try:
            preflight = self.primary._preflight(
                ScrapeRequest(url=request.url, timeout_seconds=request.timeout_seconds)
            )
        except ScraperProviderError as exc:
            raise FirecrawlPreDispatchError(exc.code, str(exc), retryable=exc.retryable) from exc
        check_cancelled()
        if preflight.media_type != "text/html":
            raise FirecrawlPreDispatchError(
                AcquisitionFailureCode.UNSUPPORTED,
                "Firecrawl conversion requires verified HTML",
            )
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise FirecrawlPreDispatchError("timeout", "capture deadline exceeded", retryable=True)
        response, markdown = self.firecrawl.scrape_with_markdown(
            ScrapeRequest(
                url=request.url,
                timeout_seconds=remaining,
                verified_preflight=preflight.verified_context(request.url),
            )
        )
        check_cancelled()
        if response.resolved_url != preflight.final_url:
            raise ScraperProviderError(
                AcquisitionFailureCode.INACCESSIBLE,
                "Firecrawl source differs from verified source",
            )
        try:
            if len(markdown.encode()) > request.max_html_bytes:
                raise NormalizationError("too_large", "converted page exceeds bound")
            doc = capture_web(preflight.payload, policy=request.policy, markdown=markdown)
        except NormalizationError as exc:
            raise ScraperProviderError(
                "unusable_empty"
                if exc.code == "empty_content"
                else AcquisitionFailureCode.UNSUPPORTED,
                str(exc),
                retryable=exc.retryable,
            ) from exc
        check_cancelled()
        if monotonic() >= deadline:
            raise ScraperTimeoutError("timeout", "capture deadline exceeded", retryable=True)
        return MappedResponse(
            resolved_url=preflight.final_url,
            original_url=request.url,
            canonical_url=response.canonical_url,
            content_type=preflight.media_type,
            text=doc.text,
            snapshot_sha256=doc.mapping.text_sha256,
            word_count=doc.word_count,
            truncated=doc.truncated,
            mapping=doc.mapping,
            map_sha256=doc.map_sha256,
            rendered=True,
            acquisition_version="researchassistant-v3-acquisition-v1",
            provider_name=request.provider,
            provider_version=request.provider_version,
            media_type_provenance=response.media_type_provenance,
        )
