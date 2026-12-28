from __future__ import annotations

import argparse
import sqlite3
import sys
from collections.abc import Callable, Mapping
from contextlib import nullcontext
from decimal import Decimal, InvalidOperation
from os import environ, urandom
from pathlib import Path
from uuid import UUID

from pydantic import ValidationError as PydanticValidationError

import researchassistant.runtime.application_runtime as application_runtime
from researchassistant.agents.v2_final_output import render_v2_final_output
from researchassistant.api.live_progress import (
    snapshot_from_v2_progress,
    snapshot_from_v2_result,
)
from researchassistant.api.security import redact_text

# Retain the historical symbol as an explicit compatibility seam for callers and tests.
from researchassistant.common.pipeline_errors import (
    ClaimMismatchError,
    FingerprintMismatchError,
)
from researchassistant.contracts.models import (
    V2_PIPELINE_IDENTITY,
    V2_POLICY_IDENTITY,
    DiscoveryProvider,
    PresentationTone,
    ReportLength,
    ResearchControls,
    ResearchDepth,
    ResearchDirections,
    ResearchFocus,
    ResearchMode,
)
from researchassistant.contracts.provider_results import (
    ProviderPipelineResult,
    ProviderRunStatus,
)
from researchassistant.contracts.v3_common import IncompatibleRun
from researchassistant.contracts.v3_run import V3Run
from researchassistant.evidence.brief_export import (
    BriefExportFormat,
    export_released_brief,
)
from researchassistant.platform_support.desktop_settings import (
    CitationProvider,
    V3InterfaceSettings,
)
from researchassistant.providers.config import (
    CaptureConfig,
    ProviderConfigurationError,
    RunCeilings,
    WigoloConfig,
)
from researchassistant.providers.llm import V2CancellationRequested
from researchassistant.providers.mimo_factory import MimoProviderFactoryConfig
from researchassistant.providers.model_choices import (
    ACTIVE_MODEL_STAGES,
    ModelChoice,
    StageModelSelections,
    V3SavedStageModels,
    V3StageModelSelections,
)
from researchassistant.providers.v2_budget import V2RunCeilings
from researchassistant.providers.v2_factory import (
    V2ProductionFactoryConfig,
    build_v2_production_bundle,
)
from researchassistant.research.fixture_pipeline import run_fixture_pipeline
from researchassistant.research.pipeline_artifacts import FixturePipelineError
from researchassistant.research.pipeline_compatibility import (
    LegacyPipelineRunner,
    require_v2_resume_compatible,
)
from researchassistant.research.v2_orchestrator import (
    V2_PRODUCTION_ARTIFACT_KEY,
    V2_PRODUCTION_LEGACY_ARTIFACT_KEY,
    V2_PRODUCTION_PHASE13_ARTIFACT_KEY,
    V2ProductionPipelineResult,
    V2ProductionState,
    configured_v2_providers,
    run_v2_production_pipeline,
    run_v3_production_pipeline,
    v2_cancellation_requested,
)
from researchassistant.runtime.application_runtime import CLIExitCode as CLIExitCode
from researchassistant.storage.database_lock import database_lock
from researchassistant.storage.provider_history import inspect_provider_run
from researchassistant.storage.run_cancellation import request_run_cancellation
from researchassistant.storage.store import (
    DatabaseCompatibilityError,
    open_read_only_store,
    read_provider_run_contract,
    read_v2_artifact,
)


class CLIArgumentError(ValueError):
    """Invalid command-line input without argparse's process-level exit."""


def _safe_run_error(value: object, environment: Mapping[str, str]) -> str:
    """Keep provider diagnostics useful without exposing configured credentials."""
    return redact_text(
        value,
        secrets=(value for key, value in environment.items() if key.endswith("_API_KEY")),
    )


_TEXT_PROVIDER_FIELDS = {
    "exa": "useExa",
    "openalex": "useOpenAlex",
    "arxiv": "useArxiv",
    "pubmed": "usePubmed",
    "serper": "useSerper",
    "serper_scholar": "useSerperScholar",
    "serpsearch": "useSerpSearch",
    "brave": "useBrave",
}


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise CLIArgumentError(message)


def main(
    argv: list[str] | None = None,
    *,
    legacy_runner: LegacyPipelineRunner | None = None,
    identity_provider: Callable[[], str] | None = None,
) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except CLIArgumentError as exc:
        print(f"invalid input: {exc}", file=sys.stderr)
        return CLIExitCode.INVALID_INPUT

    if args.command == "run-fixture":
        return _run_fixture_command(args.fixture_dir, args.output_dir)
    if args.command == "run":
        return _run_live_command(
            args,
            environment=environ,
            legacy_runner=legacy_runner,
            identity_provider=(
                identity_provider if identity_provider is not None else repository_identity
            ),
        )
    if args.command == "inspect-run":
        return _inspect_run_command(args.db_path, args.run_id)
    if args.command == "cancel-run":
        return _cancel_run_command(args.db_path, args.run_id, args.reason)
    if args.command == "list-backups":
        return _list_backups_command(args.db_path)
    if args.command == "restore-backup":
        return _restore_backup_command(args.backup_path, args.output_path)
    if args.command == "import-history":
        return _import_history_command(args.source_path, args.destination_dir)
    if args.command == "record-report-review":
        from researchassistant.api.application_services.result_reads import (
            read_evidence,
        )
        from researchassistant.evidence.report_review import (
            V2ReportStudyReview,
            record_review,
        )

        try:
            review = V2ReportStudyReview.model_validate_json(args.review_path.read_text())
            display = read_evidence(args.db_path, review.run_id)
            record_review(args.db_path, display, review)
        except Exception:
            print(
                (
                    "Report review could not be recorded. Check the review schema, "
                    "evidence references and captured provenance."
                ),
                file=sys.stderr,
            )
            return CLIExitCode.INVALID_INPUT
        print(f"Recorded report review for {review.run_id}.")
        return CLIExitCode.RELEASED
    if args.command == "export-brief":
        return _export_brief_command(args.db_path, args.run_id, args.output_path, args.format)
    parser.print_help()
    return CLIExitCode.INVALID_INPUT


def _build_parser() -> argparse.ArgumentParser:
    parser = _ArgumentParser(
        prog="ResearchAssistant",
        description="Command-line interface for ResearchAssistant.",
        epilog=(
            "Research exit codes: released=0, blocked=10, failed=11, cancelled=12, "
            "running/nonterminal=13, configuration=20, invalid-input=21. A successful "
            "cancel-run administrative request also returns 0."
        ),
    )
    subparsers = parser.add_subparsers(dest="command")
    run_fixture = subparsers.add_parser(
        "run-fixture",
        help="Run a deterministic offline fixture pipeline.",
    )
    run_fixture.add_argument("fixture_dir", type=Path)
    run_fixture.add_argument("--output-dir", type=Path, default=None)
    live_run = subparsers.add_parser(
        "run",
        help="Run or compatibly resume the approved live provider pipeline.",
    )
    live_run.add_argument("claim", help="Exact public, non-sensitive claim to research.")
    live_run.add_argument("--db-path", type=Path, required=True)
    live_run.add_argument("--run-id", type=UUID, default=None)
    live_run.add_argument("--max-tokens", type=int, required=True)
    live_run.add_argument("--max-cost-usd", default="0.20")
    live_run.add_argument("--max-llm-calls", type=int, default=160)
    live_run.add_argument(
        "--model",
        action="append",
        default=[],
        metavar="STAGE=CHOICE",
        help="Choose a supported model and effort for a research stage; repeat per stage.",
    )
    live_run.add_argument(
        "--metadata-depth",
        type=int,
        choices=(10, 20, 30, 50),
        default=None,
        help="Metadata search depth (default 30), subject to provider budgets.",
    )
    live_run.add_argument(
        "--sources-per-direction",
        type=int,
        choices=(5, 7, 10, 15, 20, 30),
        default=10,
        help="Target sources per research direction per round (default 10).",
    )
    live_run.add_argument(
        "--seed-expansion",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Expand from strong papers (default enabled on fresh runs).",
    )
    live_run.add_argument(
        "--scholarly-search-mode",
        choices=("lexical", "semantic", "auto"),
        default=None,
        help="Scholarly query mode (default lexical).",
    )
    live_run.add_argument(
        "--semantic-retrieval",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Enable semantic source retrieval (default enabled).",
    )
    live_run.add_argument(
        "--text-provider",
        action="append",
        choices=list(_TEXT_PROVIDER_FIELDS),
        help="Select a text discovery provider; repeat to select multiple providers.",
    )
    live_run.add_argument("--citation-provider", action="append", choices=list(CitationProvider))
    live_run.add_argument(
        "--firecrawl-max-cost-usd",
        default=None,
        help="Estimated USD budget for up to 10 Firecrawl fallbacks per run. Zero disables them.",
    )
    live_run.add_argument("--depth", type=ResearchDepth, default=ResearchDepth.STANDARD)
    live_run.add_argument("--length", type=ReportLength, default=ReportLength.REPORT)
    live_run.add_argument("--tone", type=PresentationTone, default=PresentationTone.NEUTRAL)
    live_run.add_argument("--focus-geographic-area", default=None)
    live_run.add_argument("--focus-timeframe", default=None)
    live_run.add_argument("--focus-population", default=None)
    live_run.add_argument("--focus-analytical-lens", default=None)
    inspect_run = subparsers.add_parser(
        "inspect-run",
        help="Inspect a partial or terminal provider run.",
    )
    inspect_run.add_argument("db_path", type=Path)
    inspect_run.add_argument("run_id", type=UUID)
    cancel_run = subparsers.add_parser(
        "cancel-run",
        help="Persist cancellation for observation at a cooperative boundary.",
    )
    cancel_run.add_argument("db_path", type=Path)
    cancel_run.add_argument("run_id", type=UUID)
    cancel_run.add_argument("--reason", default="cancellation requested by user")
    list_backups = subparsers.add_parser(
        "list-backups",
        help="List verified recovery backups for a database.",
    )
    list_backups.add_argument("--db-path", type=Path, required=True)
    restore_backup = subparsers.add_parser(
        "restore-backup",
        help="Restore a verified backup to a new database path.",
    )
    restore_backup.add_argument("--backup-path", type=Path, required=True)
    restore_backup.add_argument("--output-path", type=Path, required=True)
    import_history = subparsers.add_parser(
        "import-history",
        help="Copy history from an existing database into application storage.",
    )
    import_history.add_argument("--source-path", type=Path, required=True)
    import_history.add_argument("--destination-dir", type=Path, default=None)
    export_brief = subparsers.add_parser(
        "export-brief",
        help="Export a released brief locally as Markdown, PDF, or Word DOCX.",
    )
    export_brief.add_argument("db_path", type=Path)
    export_brief.add_argument("run_id", type=UUID)
    export_brief.add_argument("output_path", type=Path)
    export_brief.add_argument("--format", type=BriefExportFormat, required=True)
    review = subparsers.add_parser(
        "record-report-review",
        help="Validate and immutably record a reviewed study opening and publication provenance.",
    )
    review.add_argument("db_path", type=Path)
    review.add_argument("review_path", type=Path)
    return parser


def _parse_stage_models(values: list[str]) -> StageModelSelections:
    selected = StageModelSelections().model_dump(mode="json")
    allowed = {stage.value for stage in ACTIVE_MODEL_STAGES}
    seen: set[str] = set()
    for value in values:
        stage, separator, choice = value.partition("=")
        if not separator or stage not in allowed or stage in seen:
            raise ValueError(f"invalid or repeated --model stage: {value}")
        try:
            selected[stage] = ModelChoice(choice).value
        except ValueError as exc:
            raise ValueError(f"unsupported --model choice: {choice}") from exc
        seen.add(stage)
    return StageModelSelections.model_validate(selected)


def parse_v3_stage_models(
    values: list[str],
    saved: V3SavedStageModels | None = None,
) -> V3StageModelSelections:
    """Resolve current stage choices for a fresh V3 execution."""
    selected = (saved or V3SavedStageModels()).model_dump(mode="json")
    seen: set[str] = set()
    for value in values:
        stage, separator, choice = value.partition("=")
        if stage == "gap_analysis":
            stage = "research_director"
        if not separator or stage not in selected or stage in seen:
            raise ValueError("Invalid or repeated --model stage")
        selected[stage] = choice
        seen.add(stage)
    try:
        return V3StageModelSelections.model_validate(selected)
    except PydanticValidationError as exc:
        raise ValueError(
            "Unsupported or retired --model choice. Select a current model and effort."
        ) from exc


def parse_v3_settings(argv: list[str], saved: V3InterfaceSettings) -> V3InterfaceSettings:
    """Internal, offline CLI overrides. Do not mutate the native preference file."""
    parser = _ArgumentParser(prog="ResearchAssistant settings")
    parser.add_argument("--model", action="append", default=[], metavar="STAGE=CHOICE")
    parser.add_argument("--semantic-retrieval", action=argparse.BooleanOptionalAction)
    parser.add_argument("--seed-expansion", action=argparse.BooleanOptionalAction)
    citations = parser.add_mutually_exclusive_group()
    citations.add_argument("--citation-provider", action="append", choices=list(CitationProvider))
    citations.add_argument("--no-citations", action="store_true")
    parser.add_argument("--text-provider", action="append", choices=list(_TEXT_PROVIDER_FIELDS))
    parser.add_argument("--max-cost-usd", default=saved.maxCost)
    parser.add_argument("--max-tokens", type=int, default=saved.maxTokens)
    parser.add_argument("--max-llm-calls", type=int, default=saved.maxCalls)
    args = parser.parse_args(argv)
    fields = saved.model_dump()
    fields.update(
        stageModels=parse_v3_stage_models(args.model, saved.stageModels).model_dump(),
        maxCost=args.max_cost_usd,
        maxTokens=args.max_tokens,
        maxCalls=args.max_llm_calls,
    )
    if args.semantic_retrieval is not None:
        fields["semanticRetrieval"] = args.semantic_retrieval
    if args.seed_expansion is not None:
        fields["seedExpansionEnabled"] = args.seed_expansion
    if args.citation_provider or args.no_citations:
        fields["citationProviders"] = args.citation_provider or ()
    if args.text_provider:
        fields.update(
            {key: name in args.text_provider for name, key in _TEXT_PROVIDER_FIELDS.items()}
        )
    try:
        return V3InterfaceSettings.model_validate(fields)
    except PydanticValidationError as exc:
        raise CLIArgumentError("Check provider choices and budget limits.") from exc


def _run_live_command(
    args: argparse.Namespace,
    *,
    environment: Mapping[str, str],
    legacy_runner: LegacyPipelineRunner | None,
    identity_provider: Callable[[], str],
) -> int:
    from researchassistant.storage.v3_transactions import saved_identity

    if legacy_runner is not None:
        return _execute_live_command(
            args,
            environment=environment,
            legacy_runner=legacy_runner,
            identity_provider=identity_provider,
            use_v3=False,
        )
    # Keep family selection and execution under the same database lock on resume.
    lock = database_lock(args.db_path.resolve(), blocking=True) if args.run_id else nullcontext()
    try:
        with lock:
            saved = (
                saved_identity(args.db_path.resolve(), args.run_id, requesting_v3=True)
                if args.run_id
                else None
            )
            return _execute_live_command(
                args,
                environment=environment,
                legacy_runner=None,
                identity_provider=identity_provider,
                use_v3=not (saved is not None and not isinstance(saved, V3Run)),
            )
    except (IncompatibleRun, DatabaseCompatibilityError, sqlite3.Error, OSError) as exc:
        print(f"configuration error: {_safe_run_error(exc, environment)}", file=sys.stderr)
        return CLIExitCode.CONFIGURATION_ERROR


def _execute_live_command(
    args: argparse.Namespace,
    *,
    environment: Mapping[str, str],
    legacy_runner: LegacyPipelineRunner | None,
    identity_provider: Callable[[], str],
    use_v3: bool,
) -> int:
    try:
        claim = _validate_exact_claim(args.claim)
        ceilings = _parse_run_ceilings(
            max_tokens=args.max_tokens,
            max_cost_usd=args.max_cost_usd,
            max_llm_calls=args.max_llm_calls,
        )
        stage_models = (
            parse_v3_stage_models(args.model) if use_v3 else _parse_stage_models(args.model)
        )
        if legacy_runner is not None and args.model:
            raise ValueError("per-stage model choices are available only for fresh v2 runs")
        firecrawl_cost = Decimal(args.firecrawl_max_cost_usd or "0")
        if not firecrawl_cost.is_finite() or not 0 <= firecrawl_cost <= 20:
            raise ValueError("Firecrawl estimated run budget must be between 0 and 20 USD")
        if not use_v3 and (
            args.semantic_retrieval is not None
            or args.text_provider
            or args.citation_provider
            or args.firecrawl_max_cost_usd is not None
        ):
            raise ValueError("semantic retrieval and text provider options require a V3 run")
        focus_values = {
            "geographic_area": args.focus_geographic_area,
            "timeframe": args.focus_timeframe,
            "population": args.focus_population,
            "analytical_lens": args.focus_analytical_lens,
        }
        focus = (
            ResearchFocus(**focus_values)
            if any(value is not None for value in focus_values.values())
            else None
        )
        if legacy_runner is not None and any(
            value is not None
            for value in (
                args.metadata_depth,
                args.seed_expansion,
                args.scholarly_search_mode,
            )
        ):
            raise ValueError("discovery settings are available only for fresh v2 runs")
        controls = ResearchControls(
            metadata_depth=(args.metadata_depth or 30) if legacy_runner is None else None,
            sources_per_stance_per_round=args.sources_per_direction,
            seed_expansion_enabled=(
                args.seed_expansion if args.seed_expansion is not None else True
            )
            if legacy_runner is None
            else None,
            scholarly_search_mode=(args.scholarly_search_mode or "lexical")
            if legacy_runner is None
            else None,
            depth=args.depth,
            length=args.length,
            tone=args.tone,
            focus=focus,
            discovery_providers=(
                tuple(
                    provider
                    for provider in DiscoveryProvider
                    if provider.value in args.text_provider
                )
                if args.text_provider
                else (DiscoveryProvider.EXA, DiscoveryProvider.OPENALEX)
            ),
        )
    except (ValueError, InvalidOperation, PydanticValidationError) as exc:
        print(f"invalid input: {_safe_run_error(exc, environment)}", file=sys.stderr)
        return CLIExitCode.INVALID_INPUT

    try:
        wigolo_type = CaptureConfig if use_v3 else WigoloConfig
        wigolo = wigolo_type(base_url=environment.get("WIGOLO_BASE_URL", "http://127.0.0.1:8000"))
        if use_v3 and firecrawl_cost and not environment.get("FIRECRAWL_API_KEY", "").strip():
            raise ValueError("Firecrawl requires a saved API key")
        repository_revision = identity_provider()
        if legacy_runner is not None:
            factory_config: MimoProviderFactoryConfig | V2ProductionFactoryConfig = (
                MimoProviderFactoryConfig.from_environment(
                    environment,
                    repository_revision=repository_revision,
                    wigolo=wigolo,
                    ceilings=ceilings,
                    research_controls=controls,
                )
            )
        else:
            factory_config = V2ProductionFactoryConfig.from_environment(
                {k: v for k, v in environment.items() if k != "FIRECRAWL_API_KEY" or firecrawl_cost}
                if use_v3
                else environment,
                repository_revision=repository_revision,
                wigolo=wigolo,
                discovery_providers=controls.discovery_providers,
                stage_models=stage_models,
                research_controls=controls,
                ceilings=V2RunCeilings(
                    max_physical_calls=ceilings.max_llm_calls,
                    max_total_tokens=ceilings.max_tokens,
                    max_total_cost_usd=ceilings.max_cost_usd,
                ),
            )
    except PydanticValidationError as exc:
        print(_configuration_validation_message(exc), file=sys.stderr)
        return CLIExitCode.CONFIGURATION_ERROR
    except (ProviderConfigurationError, ValueError) as exc:
        print(f"configuration error: {_safe_run_error(exc, environment)}", file=sys.stderr)
        return CLIExitCode.CONFIGURATION_ERROR

    run_id = args.run_id or UUID(bytes=urandom(16), version=4)
    db_path = args.db_path.resolve()
    if isinstance(factory_config, MimoProviderFactoryConfig):
        _print_launch_summary(db_path, run_id, claim, factory_config)
    else:
        _print_v2_launch_summary(db_path, run_id, claim, factory_config, controls, use_v3=use_v3)
    try:
        if isinstance(factory_config, MimoProviderFactoryConfig):
            if legacy_runner is None:
                raise TypeError("legacy factory requires an explicitly selected legacy runner")
            with database_lock(db_path):
                result = legacy_runner(
                    claim,
                    db_path=db_path,
                    factory_config=factory_config,
                    run_id=run_id,
                    research_controls=controls,
                )
        else:
            with database_lock(db_path, blocking=True):
                if use_v3:
                    preferences = V3InterfaceSettings(
                        stageModels=stage_models,
                        maxTokens=ceilings.max_tokens,
                        maxCost=str(ceilings.max_cost_usd),
                        maxCalls=ceilings.max_llm_calls,
                        seedExpansionEnabled=controls.seed_expansion_enabled,
                        citationProviders=args.citation_provider or (),
                        firecrawlMaxCostUsd=format(firecrawl_cost, "f"),
                        semanticRetrieval=(
                            args.semantic_retrieval if args.semantic_retrieval is not None else True
                        ),
                    )
                    bundle = build_v2_production_bundle(factory_config)
                    run_v3_production_pipeline(
                        claim,
                        db_path=db_path,
                        run_id=run_id,
                        directions=ResearchDirections(
                            support_enabled=True,
                            challenge_enabled=controls.research_mode is ResearchMode.BALANCED,
                        ),
                        controls=controls,
                        preferences=preferences,
                        factory=factory_config,
                        bundle=bundle,
                        citation_credentials=environment,
                        cancellation_requested=lambda: v2_cancellation_requested(db_path, run_id),
                        _database_lock_owned=True,
                    )
                else:
                    require_v2_resume_compatible(db_path, run_id)
                if not use_v3:
                    bundle = build_v2_production_bundle(factory_config)
                    v2_result = run_v2_production_pipeline(
                        claim,
                        db_path=db_path,
                        directions=ResearchDirections(
                            support_enabled=True,
                            challenge_enabled=controls.research_mode is ResearchMode.BALANCED,
                        ),
                        discovery_providers=factory_config.discovery_providers,
                        search_providers=bundle.search_providers,
                        wigolo_provider=bundle.wigolo,
                        firecrawl_provider=bundle.firecrawl,
                        llm_provider=bundle.llm,
                        routing_config=factory_config.routing,
                        ceilings=factory_config.ceilings,
                        research_controls=controls,
                        run_id=run_id,
                        provider_policy_fingerprint=factory_config.semantic_fingerprint_sha256(),
                        cancellation_requested=lambda: v2_cancellation_requested(db_path, run_id),
                    )
    except V2CancellationRequested as exc:
        if use_v3:
            return _inspect_run_command(db_path, run_id)
        print(f"run failed: {_safe_run_error(exc, environment)}", file=sys.stderr)
        return CLIExitCode.FAILED
    except ClaimMismatchError as exc:
        print(f"invalid input: {_safe_run_error(exc, environment)}", file=sys.stderr)
        return CLIExitCode.INVALID_INPUT
    except (FingerprintMismatchError, IncompatibleRun) as exc:
        print(f"configuration error: {_safe_run_error(exc, environment)}", file=sys.stderr)
        return CLIExitCode.CONFIGURATION_ERROR
    except PydanticValidationError as exc:
        print(_configuration_validation_message(exc), file=sys.stderr)
        return CLIExitCode.CONFIGURATION_ERROR
    except (ProviderConfigurationError, TypeError) as exc:
        print(f"configuration error: {_safe_run_error(exc, environment)}", file=sys.stderr)
        return CLIExitCode.CONFIGURATION_ERROR
    except ValueError as exc:
        print(f"invalid input: {_safe_run_error(exc, environment)}", file=sys.stderr)
        return CLIExitCode.INVALID_INPUT
    except Exception as exc:
        print(
            f"run failed before a terminal result: {type(exc).__name__}: "
            f"{_safe_run_error(exc, environment)}",
            file=sys.stderr,
        )
        return CLIExitCode.FAILED
    if use_v3:
        return _inspect_run_command(db_path, run_id)
    return (
        _print_provider_result(result)
        if isinstance(factory_config, MimoProviderFactoryConfig)
        else _print_v2_result(v2_result)
    )


def _configuration_validation_message(error: PydanticValidationError) -> str:
    """Report only application-owned field labels, never rejected values or context."""
    safe_fields = {
        "base_url",
        "api_key",
        "model",
        "stage_models",
        "timeout_seconds",
        "max_physical_calls",
        "max_total_tokens",
        "max_total_cost_usd",
        "input_usd_per_token",
        "output_usd_per_token",
    }
    fields = sorted(
        {
            part
            for item in error.errors(include_input=False, include_context=False, include_url=False)
            for part in item["loc"]
            if isinstance(part, str) and part in safe_fields
        }
    )
    suffix = ": " + ", ".join(fields) if fields else ""
    return "configuration error: invalid provider configuration fields" + suffix + "."


def _validate_exact_claim(value: str) -> str:
    if not value.strip():
        raise ValueError("claim must not be empty")
    if value != value.strip():
        raise ValueError("claim must not contain leading or trailing whitespace")
    return value


def _parse_run_ceilings(
    *,
    max_tokens: int,
    max_cost_usd: str,
    max_llm_calls: int,
) -> RunCeilings:
    try:
        cost = Decimal(max_cost_usd)
    except InvalidOperation as exc:
        raise ValueError("max cost must be a decimal number") from exc
    return RunCeilings(
        max_tokens=max_tokens,
        max_cost_usd=cost,
        max_llm_calls=max_llm_calls,
    )


def repository_identity() -> str:
    """Compatibility entry point for the shared application fingerprint."""
    return application_runtime.repository_identity()


def _print_launch_summary(
    db_path: Path,
    run_id: UUID,
    claim: str,
    config: MimoProviderFactoryConfig,
) -> None:
    print(f"database: {db_path}")
    print(f"run_id: {run_id}")
    print(f"claim: {claim}")
    print(
        "approved provider stack: Exa Search auto discovery + Wigolo 0.2.1 primary "
        "acquisition + optional Firecrawl fallback + direct Xiaomi MiMo"
    )
    print(f"exa discovery endpoint: {config.exa.base_url}")
    print(f"wigolo endpoint: {config.wigolo.base_url}")
    if config.firecrawl is None:
        print("firecrawl acquisition fallback: disabled")
    else:
        print("firecrawl acquisition fallback: enabled")
        print(f"firecrawl endpoint: {config.firecrawl.base_url}")
    print(f"mimo endpoint: {config.mimo.base_url}")
    print("model alias: mimo-v2.5-pro")
    print(f"pinned model id: {config.mimo.model}")
    print(f"repository identity: {config.repository_revision}")
    print(f"token budget: {config.ceilings.max_tokens}")
    print(f"cost budget usd: {config.ceilings.max_cost_usd}")
    print(f"physical llm call budget: {config.ceilings.max_llm_calls}")
    print(f"research depth: {config.research_controls.depth.value}")
    print(f"report length: {config.research_controls.length.value}")
    print(f"presentation tone: {config.research_controls.tone.value}")
    print(f"research focus: {config.research_controls.focus or 'none'}")


def _print_provider_result(result: ProviderPipelineResult) -> int:
    print(f"status: {result.status.value}")
    if result.status is ProviderRunStatus.RELEASED:
        print(f"rendered hash: {result.rendered_brief_hash}")
        print("final brief:")
        assert result.final_brief is not None
        print(result.final_brief, end="" if result.final_brief.endswith("\n") else "\n")
        return CLIExitCode.RELEASED
    if result.status is ProviderRunStatus.BLOCKED:
        print("rendered hash: none")
        print("validation errors:")
        assert result.validation_result is not None
        for error in result.validation_result.errors:
            print(f"- {error.code.value} at {error.location}: {error.message}")
        return CLIExitCode.BLOCKED
    if result.status is ProviderRunStatus.FAILED:
        print(f"failed stage: {result.current_stage.value}")
        print(f"reason: {result.failure_reason}")
        return CLIExitCode.FAILED
    if result.status is ProviderRunStatus.CANCELLED:
        print(f"observed cooperative boundary: {result.current_stage.value}")
        print(f"reason: {result.failure_reason}")
        print("An active request was allowed to finish before cancellation was observed.")
        return CLIExitCode.CANCELLED
    if result.status is ProviderRunStatus.RUNNING:
        print(f"current stage: {result.current_stage.value}")
        print("run state: valid and nonterminal")
        return CLIExitCode.RUNNING
    raise ValueError(f"unsupported provider run status: {result.status!r}")


def _print_v2_launch_summary(
    db_path: Path,
    run_id: UUID,
    claim: str,
    config: V2ProductionFactoryConfig,
    controls: ResearchControls,
    *,
    use_v3: bool = False,
) -> None:
    print(f"database: {db_path}")
    print(f"run id: {run_id}")
    print(f"claim: {claim}")
    print(
        "production pipeline: ResearchAssistant v3"
        if use_v3
        else "production pipeline: ResearchAssistant v2 analyzer-admission release"
    )
    print("model routes:")
    for stage, route in config.routing.preflight().routing:
        print(f"- {stage.value}: {route.logical_alias.value} ({route.physical_model})")
    print(
        "synthesis: evidence-bound model draft and independent review"
        if use_v3
        else "synthesis: deterministic Python assembly"
    )
    print(f"token budget: {config.ceilings.max_total_tokens}")
    print(f"cost budget usd: {config.ceilings.max_total_cost_usd}")
    print(f"physical llm call budget: {config.ceilings.max_physical_calls}")
    print(f"research mode: {controls.research_mode.value}")
    print(
        f"metadata depth: {controls.metadata_depth}; expand from papers: "
        f"{controls.seed_expansion_enabled}; scholarly search: {controls.scholarly_search_mode}"
    )


def _print_v2_result(result: V2ProductionPipelineResult) -> int:
    print(f"status: {result.state.value}")
    print(f"physical model calls: {result.budget.physical_calls_used}")
    print(f"token exposure: {result.budget.token_exposure}")
    if result.state is V2ProductionState.RELEASED:
        assert result.final_output is not None
        print(f"rendered hash: {result.final_output.release_validation.rendered_output_hash}")
        print("final brief:")
        print(render_v2_final_output(result.final_output))
        return CLIExitCode.RELEASED
    if result.state is V2ProductionState.BLOCKED:
        print(f"reason: {result.failure_reason}")
        return CLIExitCode.BLOCKED
    if result.state is V2ProductionState.CANCELLED:
        print(f"reason: {result.failure_reason}")
        return CLIExitCode.CANCELLED
    print(f"reason: {result.failure_reason}")
    return CLIExitCode.FAILED


def _run_fixture_command(fixture_dir: Path, output_dir: Path | None) -> int:
    try:
        result = run_fixture_pipeline(fixture_dir, output_dir=output_dir)
    except FixturePipelineError as exc:
        print(f"fixture pipeline error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"unexpected pipeline error: {exc}", file=sys.stderr)
        return 1

    print(f"run_id: {result.run_id}")
    print(f"result: {result.status}")
    print(f"database: {result.db_path}")
    print(f"audit: {result.audit_path}")
    if result.status == "released":
        print(f"rendered hash: {result.rendered_brief_hash}")
        print("final brief:")
        print(result.final_brief, end="" if result.final_brief.endswith("\n") else "\n")
    else:
        print("rendered hash: none")
        print("validation errors:")
        for error in result.validation_result.errors:
            print(f"- {error.code.value} at {error.location}: {error.message}")
    return 0


def _inspect_run_command(db_path: Path, run_id: UUID) -> int:
    try:
        from researchassistant.storage.v3_transactions import optional_checkpoint

        with open_read_only_store(db_path) as store:
            state = optional_checkpoint(store, run_id)
            manifest = store.read_run(run_id) if state is not None else None
            if state is None:
                try:
                    identity = store.connection.execute(
                        "SELECT pipeline_identity, policy_identity FROM v2_run_identities "
                        "WHERE run_id = ?",
                        (str(run_id),),
                    ).fetchone()
                except sqlite3.OperationalError:
                    identity = None
                if identity is not None and identity["pipeline_identity"] == V2_PIPELINE_IDENTITY:
                    if identity["policy_identity"] != V2_POLICY_IDENTITY:
                        raise ValueError(
                            "persisted v2 run identity is incompatible with this pipeline"
                        )
                    return _inspect_v2_run_command(db_path, run_id, store.connection)
                result = inspect_provider_run(db_path, run_id, source=store.connection)
                try:
                    contract = read_provider_run_contract(store.connection, run_id)
                except KeyError:
                    contract = None
        if state is not None and manifest is not None:
            from researchassistant.storage.v3_metrics import metrics, terminal_status
            from researchassistant.storage.v3_projection import validated

            view = validated(state)
            progress = metrics(state, view)
            status = terminal_status(state, manifest.status, view)
            print(f"database: {db_path.resolve()}")
            print(f"run_id: {run_id}")
            print(f"claim: {state.identity.raw_claim}")
            print(f"status: {status.value}")
            print(f"rounds: {progress.rounds}; actions: {progress.actions}")
            print(
                f"analyzed works: {progress.analyzed_sources}; "
                f"findings: {progress.admitted_findings}"
            )
            print(f"pending groups: {progress.pending_groups}")
            released = bool(
                manifest.status.value == "completed" and state.release and state.release.publication
            )
            print(f"released: {'yes' if released else 'no'}")
            if released and state.release and state.release.publication:
                print(f"rendered hash: {state.release.release_sha256}")
                print(state.release.publication.text)
                return CLIExitCode.RELEASED
            return {
                "failed": CLIExitCode.FAILED,
                "cancelled": CLIExitCode.CANCELLED,
                "planned": CLIExitCode.RUNNING,
                "running": CLIExitCode.RUNNING,
            }.get(status.value, CLIExitCode.BLOCKED)
    except Exception as exc:
        print(f"run inspection error: {exc}", file=sys.stderr)
        return CLIExitCode.INVALID_INPUT
    print(f"database: {db_path.resolve()}")
    print(f"run_id: {result.run_id}")
    print(f"claim: {result.raw_claim}")
    print(f"status: {result.status.value}")
    print(f"current stage: {result.current_stage.value}")
    print("checkpoints:")
    if not result.checkpoints:
        print("- none")
    for checkpoint in result.checkpoints:
        suffix = f"; reason={checkpoint.failure_reason}" if checkpoint.failure_reason else ""
        print(
            f"- {checkpoint.stage_key}: {checkpoint.status.value}; "
            f"updated={checkpoint.updated_at.isoformat()}{suffix}"
        )
    completed_checkpoints = sum(
        checkpoint.status.value in {"completed", "blocked"} for checkpoint in result.checkpoints
    )
    print(
        f"checkpoint progress: {completed_checkpoints}/5 complete; "
        "completed checkpoints reuse on resume"
    )
    print("retrieval attempts:")
    retrieval_outcomes = []
    if result.researcher_result is not None:
        for side in (
            result.researcher_result.supporting,
            result.researcher_result.opposing,
        ):
            if side.retrieval_batch is not None:
                retrieval_outcomes.extend(side.retrieval_batch.outcomes)
    if not retrieval_outcomes:
        print("- none")
    for outcome in retrieval_outcomes:
        retrieval = outcome.retrieval
        details = [
            f"round={retrieval.query_round}",
            f"rank={retrieval.search_rank}",
            f"url={retrieval.source_url}",
            f"status={outcome.scrape_status.value}",
            f"attempts={outcome.attempts_made}",
        ]
        if outcome.failure_code:
            details.append(f"failure={outcome.failure_code}: {outcome.failure_message or ''}")
        print(f"- {'; '.join(details)}")
    print("model attempts:")
    if not result.model_attempts:
        print("- none")
    for attempt in result.model_attempts:
        details = [
            f"stage={attempt.stage}",
            f"model={attempt.model_alias}",
            f"attempt={attempt.attempt_number}",
            f"status={attempt.status.value}",
        ]
        if attempt.pinned_model_snapshot:
            details.append(f"pinned={attempt.pinned_model_snapshot}")
        if attempt.failure_code:
            details.append(f"failure={attempt.failure_code}: {attempt.failure_reason}")
        print(f"- {'; '.join(details)}")
    print("researcher failures:")
    researcher_failures = []
    if result.researcher_result is not None:
        researcher_failures = [
            *result.researcher_result.supporting.failures,
            *result.researcher_result.opposing.failures,
        ]
    if not researcher_failures:
        print("- none")
    for failure in researcher_failures:
        print(f"- {failure.stage}; {failure.code}: {failure.message}")
    print("validation errors:")
    if result.validation_result is None or not result.validation_result.errors:
        print("- none")
    else:
        for error in result.validation_result.errors:
            print(f"- {error.code.value} at {error.location}: {error.message}")
    print("usage:")
    print(f"- physical model calls: {result.model_calls_used}")
    print(f"- retrieval attempts: {result.retrieval_attempts_used}")
    accounting = result.usage_accounting
    if accounting.token_complete:
        print(f"- exact total tokens: {accounting.exact_total_tokens}")
    else:
        print("- exact total tokens: unknown (usage incomplete)")
        print(f"- known token subtotal: {accounting.known_token_subtotal}")
    if accounting.cost_complete:
        print(f"- exact total cost usd: {accounting.exact_total_cost_usd}")
    else:
        print("- exact total cost usd: unknown (usage incomplete)")
        print(f"- known cost subtotal usd: {accounting.known_cost_subtotal_usd}")
    token_exposure = accounting.conservative_reserved_tokens
    cost_exposure = accounting.conservative_reserved_cost_usd
    token_exposure_display = token_exposure if token_exposure is not None else "unprovable"
    print(f"- conservative token exposure: {token_exposure_display}")
    print(
        "- conservative cost exposure usd: "
        f"{cost_exposure if cost_exposure is not None else 'unprovable'}"
    )
    if contract is None:
        print("provider identity: unavailable (legacy provider run)")
    else:
        print(f"provider identity: {contract.provider_identity}")
        print(f"adapter identity: {contract.adapter_identity}")
        print(f"model identity: {contract.model_identity}")
        print(f"prompt identity: {contract.prompt_identity}")
        print(f"schema identity: {contract.schema_identity}")
        print(f"normalization identity: {contract.normalization_identity}")
        print(f"policy identity: {contract.policy_identity}")
        print(f"repository identity: {contract.repository_revision}")
        print(f"fingerprint: {contract.fingerprint_sha256}")
    if result.failure_reason:
        print(f"reason: {result.failure_reason}")
    print(f"rendered hash: {result.rendered_brief_hash or 'none'}")
    if result.final_brief is not None:
        print("final brief:")
        print(result.final_brief, end="" if result.final_brief.endswith("\n") else "\n")
    return _exit_for_status(result.status)


def _inspect_v2_run_command(db_path: Path, run_id: UUID, source: sqlite3.Connection) -> int:
    """Render a persisted v2 run from its read-only artifacts and physical-call audit."""
    try:
        result_artifact = None
        for artifact_key in (
            V2_PRODUCTION_ARTIFACT_KEY,
            V2_PRODUCTION_PHASE13_ARTIFACT_KEY,
            V2_PRODUCTION_LEGACY_ARTIFACT_KEY,
        ):
            try:
                result_artifact = read_v2_artifact(source, run_id, artifact_key)
            except KeyError:
                continue
            break
        if result_artifact is not None:
            result = V2ProductionPipelineResult.model_validate_json(result_artifact.payload_json)
            snapshot = snapshot_from_v2_result(
                result, source=source, db_path=str(db_path.resolve())
            )
        else:
            providers = configured_v2_providers(source, run_id)
            snapshot = snapshot_from_v2_progress(
                str(db_path.resolve()), run_id, providers, source=source
            )
        contract = None
        try:
            contract = read_provider_run_contract(source, run_id)
        except KeyError:
            pass
    except Exception as exc:
        print(f"run inspection error: {exc}", file=sys.stderr)
        return CLIExitCode.INVALID_INPUT

    print(f"database: {db_path.resolve()}")
    print(f"run_id: {run_id}")
    print(f"claim: {snapshot.raw_claim}")
    print(f"status: {snapshot.classification}")
    print(f"current stage: {snapshot.stage}")
    print("checkpoints:")
    print(f"- {snapshot.latest_checkpoint}: {snapshot.classification}")
    print("retrieval attempts:")
    retrieval_count = snapshot.retrieval_attempts_used
    print(f"- count: {retrieval_count}")
    print("model attempts:")
    print(f"- physical model calls: {snapshot.model_calls_used}")
    print("researcher failures:")
    if snapshot.classification in {"failed", "blocked", "cancelled"}:
        print(f"- {snapshot.message}")
    else:
        print("- none")
    print("validation errors:")
    if snapshot.validation_errors:
        for error in snapshot.validation_errors:
            print(f"- {error}")
    else:
        print("- none")
    print("usage:")
    print(f"- physical model calls: {snapshot.model_calls_used}")
    print(f"- retrieval attempts: {retrieval_count}")
    if snapshot.token_usage_complete:
        print(f"- exact total tokens: {snapshot.total_tokens}")
    else:
        print("- exact total tokens: unknown (usage incomplete)")
        print(f"- known token subtotal: {snapshot.known_token_subtotal}")
    if snapshot.cost_usage_complete:
        print(f"- exact total cost usd: {snapshot.total_cost_usd}")
    else:
        print("- exact total cost usd: unknown (usage incomplete)")
        print(f"- known cost subtotal usd: {snapshot.known_cost_subtotal_usd}")
    print(f"- conservative token exposure: {snapshot.conservative_reserved_tokens}")
    print(f"- conservative cost exposure usd: {snapshot.conservative_reserved_cost_usd}")
    if contract is None:
        print("provider identity: unavailable")
    else:
        print(f"provider identity: {contract.provider_identity}")
        print(f"model identity: {contract.model_identity}")
        print(f"fingerprint: {contract.fingerprint_sha256}")
    if snapshot.classification in {"failed", "blocked", "cancelled"}:
        print(f"reason: {snapshot.message}")
    print(f"rendered hash: {snapshot.rendered_brief_hash or 'none'}")
    if snapshot.final_brief is not None:
        print("final brief:")
        print(
            snapshot.final_brief,
            end="" if snapshot.final_brief.endswith("\n") else "\n",
        )
    return snapshot.exit_code if snapshot.exit_code is not None else CLIExitCode.RUNNING


def _cancel_run_command(db_path: Path, run_id: UUID, reason: str) -> int:
    try:
        request = request_run_cancellation(db_path, run_id, reason=reason)
    except Exception as exc:
        print(f"cancellation request error: {exc}", file=sys.stderr)
        return CLIExitCode.INVALID_INPUT
    print(f"run_id: {request.run_id}")
    print("persisted: yes")
    print(f"cancellation requested at: {request.requested_at.isoformat()}")
    print(f"reason: {request.reason}")
    print("The request will be observed cooperatively; an active call may run to its deadline.")
    return CLIExitCode.RELEASED


def _list_backups_command(db_path: Path) -> int:
    try:
        from researchassistant.storage.database_recovery import list_backups

        backups = list_backups(db_path)
    except Exception as exc:
        return _database_maintenance_error("backup listing", exc)
    print(f"database: {db_path.resolve()}")
    print(f"backup_count: {len(backups)}")
    for backup in backups:
        print(f"backup: {backup.path}")
        print(f"schema_version: {backup.schema_version}")
        print(f"created_at: {backup.created_at}")
    if not backups:
        print("No verified backups are available.")
    return CLIExitCode.RELEASED


def _restore_backup_command(backup_path: Path, output_path: Path) -> int:
    try:
        from researchassistant.storage.database_recovery import restore_backup

        restored_path = restore_backup(backup_path, output_path)
    except Exception as exc:
        return _database_maintenance_error("backup restore", exc)
    print(f"restored_database: {restored_path}")
    return CLIExitCode.RELEASED


def _import_history_command(source_path: Path, destination_dir: Path | None) -> int:
    try:
        from researchassistant.storage.history_import import import_history

        result = import_history(source_path, destination_dir=destination_dir)
    except Exception as exc:
        return _database_maintenance_error("history import", exc)
    print(f"database: {result.db_path}")
    print(f"imported_runs: {result.run_count}")
    return CLIExitCode.RELEASED


def _database_maintenance_error(action: str, error: Exception) -> int:
    if isinstance(error, FileExistsError):
        print(
            f"{action} error: the destination already exists; choose a new database path.",
            file=sys.stderr,
        )
        return CLIExitCode.INVALID_INPUT
    expected_input_error = isinstance(
        error,
        (DatabaseCompatibilityError, OSError, ValueError, sqlite3.Error),
    )
    if expected_input_error:
        print(
            f"{action} error: the database path or contents could not be used.",
            file=sys.stderr,
        )
        return CLIExitCode.INVALID_INPUT
    print(
        f"{action} failed: an unexpected error prevented completion.",
        file=sys.stderr,
    )
    return CLIExitCode.FAILED


def _export_brief_command(
    db_path: Path,
    run_id: UUID,
    output_path: Path,
    export_format: BriefExportFormat,
) -> int:
    try:
        exported = export_released_brief(db_path, str(run_id), output_path, export_format)
    except Exception as exc:
        print(f"brief export error: {exc}", file=sys.stderr)
        return CLIExitCode.INVALID_INPUT
    print(f"exported: {exported.output_path}")
    print(f"run_id: {exported.metadata.run_id}")
    print(f"rendered hash: {exported.metadata.rendered_brief_hash}")
    print(f"generated at: {exported.metadata.generated_at.isoformat()}")
    return CLIExitCode.RELEASED


def _exit_for_status(status: ProviderRunStatus) -> int:
    if status is ProviderRunStatus.RELEASED:
        return CLIExitCode.RELEASED
    if status is ProviderRunStatus.BLOCKED:
        return CLIExitCode.BLOCKED
    if status is ProviderRunStatus.FAILED:
        return CLIExitCode.FAILED
    if status is ProviderRunStatus.CANCELLED:
        return CLIExitCode.CANCELLED
    if status is ProviderRunStatus.RUNNING:
        return CLIExitCode.RUNNING
    raise ValueError(f"unsupported provider run status: {status!r}")


if __name__ == "__main__":
    raise SystemExit(main())
