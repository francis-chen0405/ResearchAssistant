"""Versioned identity of the exact evidence supplied to final model stages."""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from pydantic import BaseModel

from researchassistant.common.resources import prompt_resource
from researchassistant.contracts.v3_common import digest
from researchassistant.providers.llm import LLMRequest, LLMStage, load_prompt_file

if TYPE_CHECKING:
    from researchassistant.contracts.v3_settings import V3StageRoute
    from researchassistant.providers.v3_forecast import RequestBound


def final_prompt_name(stage: LLMStage) -> str:
    if stage not in {LLMStage.SYNTHESIZER, LLMStage.REVIEWER}:
        raise ValueError("not a final stage")
    return "v3_synthesis_v1.md" if stage is LLMStage.SYNTHESIZER else "v3_review_v1.md"


def final_binding(stage: LLMStage, artifact: BaseModel, output_name: str) -> str:
    if stage not in {LLMStage.SYNTHESIZER, LLMStage.REVIEWER}:
        raise ValueError("not a final stage")
    name = final_prompt_name(stage)
    prompt = load_prompt_file(prompt_resource(name), expected_stage=stage)
    return digest(
        f"{prompt.version}/{prompt.sha256}/{output_name}/{digest(artifact.model_dump_json())}"
    )


def request_final_binding(request: LLMRequest) -> str:
    artifact = request.input_artifact
    name = final_prompt_name(request.stage)
    expected = load_prompt_file(prompt_resource(name), expected_stage=request.stage)
    if (
        not isinstance(artifact, BaseModel)
        or request.rendered_prompt != (request.prompt.text + "\n" + artifact.model_dump_json())
        or request.prompt != expected
    ):
        raise ValueError("final request differs from its evidence artifact")
    return final_binding(request.stage, artifact, request.requested_output_type.__name__)


def expected_final_bound(
    run_id: UUID,
    owner: UUID,
    stage: LLMStage,
    artifact: BaseModel,
    output: type[BaseModel],
    route: V3StageRoute,
) -> RequestBound:
    """Reconstruct a secret-free final request for journal authorization."""
    from pydantic import SecretStr

    from researchassistant.providers.config import MimoRouteConfig, OpenAIChoiceConfig
    from researchassistant.providers.llm import GenerationSettings, ModelAlias
    from researchassistant.providers.model_choices import v3_option_for
    from researchassistant.providers.v3_forecast import request_bound

    alias = ModelAlias(route.choice)
    option = v3_option_for(alias)
    config_type = OpenAIChoiceConfig if option.provider == "openai" else MimoRouteConfig
    config = config_type(
        api_key=SecretStr(""),
        base_url=option.base_url,
        model=option.model,
        max_completion_tokens=route.completion_tokens,
    )
    prompt = load_prompt_file(prompt_resource(final_prompt_name(stage)), expected_stage=stage)
    request = LLMRequest(
        run_id=run_id,
        stage=stage,
        prompt=prompt,
        rendered_prompt=prompt.text + "\n" + artifact.model_dump_json(),
        input_artifact=artifact,
        input_artifact_ids=(owner,),
        requested_output_type=output,
        model_alias=alias,
        generation=GenerationSettings(temperature=None),
    )
    return request_bound(request, config, option, route)
