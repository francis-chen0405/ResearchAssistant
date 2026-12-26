"""Fresh V3 defaults and explicit saved limits remain independent."""

from researchassistant.api.http_contracts import ResearchStartInput, V3ConfigurationCheckInput
from researchassistant.contracts.v3_rounds import V3RoundLimits
from researchassistant.platform_support.desktop_settings import (
    InterfaceSettings,
    V3InterfaceSettings,
)
from researchassistant.providers.v2_budget import V2RunCeilings


def test_v3_token_default_and_saved_override() -> None:
    assert V3RoundLimits().model_tokens_per_run == 5_000_000
    assert V3InterfaceSettings().maxTokens == 5_000_000
    assert ResearchStartInput(raw_claim="Claim").max_tokens == 5_000_000
    assert V3ConfigurationCheckInput().max_tokens == 5_000_000
    assert V2RunCeilings(max_total_tokens=5_000_000).max_total_tokens == 5_000_000
    assert V3InterfaceSettings(maxTokens=1_000_000).maxTokens == 1_000_000
    assert InterfaceSettings().maxTokens == 1_000_000
