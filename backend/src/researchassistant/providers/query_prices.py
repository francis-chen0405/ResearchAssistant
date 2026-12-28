"""Per-physical-request tariffs and hard service limits shared by both run families."""

from decimal import ROUND_CEILING, Decimal

from researchassistant.contracts.discovery_capabilities import get_query_capabilities
from researchassistant.contracts.model_contracts import DiscoveryProvider

PROVIDER_CAPS = {
    DiscoveryProvider.OPENALEX: 10,
    DiscoveryProvider.ARXIV: 6,
    DiscoveryProvider.PUBMED: 6,
    DiscoveryProvider.EXA: 18,
    DiscoveryProvider.SERPSEARCH: 12,
    DiscoveryProvider.BRAVE: 6,
    DiscoveryProvider.SERPER: 6,
    DiscoveryProvider.SERPER_SCHOLAR: 6,
}
# Distinct mode price bases are frozen even when current documented rates coincide.
COSTS = {
    DiscoveryProvider.OPENALEX: Decimal("0.001"),
    DiscoveryProvider.EXA: Decimal("0.01"),
    DiscoveryProvider.SERPSEARCH: Decimal("0.01"),
    DiscoveryProvider.BRAVE: Decimal("0.005"),
    DiscoveryProvider.SERPER: Decimal("0.001"),
    DiscoveryProvider.SERPER_SCHOLAR: Decimal("0.001"),
    DiscoveryProvider.ARXIV: Decimal("0"),
    DiscoveryProvider.PUBMED: Decimal("0"),
}


def request_cost(provider: DiscoveryProvider, depth: int) -> Decimal:
    """Freeze an upper bound for metadata-only auto searches, without widening totals."""
    if provider is DiscoveryProvider.EXA:
        count = min(depth, get_query_capabilities(provider).max_metadata_per_operation)
        documented = Decimal("0.007") + Decimal("0.001") * max(0, count - 10)
        return max(Decimal("0.01"), documented.quantize(Decimal("0.01"), rounding=ROUND_CEILING))
    return COSTS[provider]
