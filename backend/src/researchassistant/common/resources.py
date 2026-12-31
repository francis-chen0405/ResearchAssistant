"""Canonical executable resources for source, installed and frozen runtimes."""

import sys
from importlib.resources import files
from importlib.resources.abc import Traversable

PROMPT_NAMES = (
    "v3_analysis_v1.md",
    "v3_analysis_v2.md",
    "v3_analysis_v3.md",
    "v3_analysis_v4.md",
    "v3_director_v1.md",
    "v3_synthesis_v1.md",
    "v3_review_v1.md",
    "v3_director_v2.md",
    "v3_director_v3.md",
    "v3_search_v1.md",
    "v3_search_v2.md",
    "v3_initial_planner_v1.md",
    "v3_findings_v1.md",
    "v3_findings_v2.md",
    "v3_findings_v3.md",
    "v3_scout_v2.md",
    "v3_source_selection_v1.md",
    "v3_source_selection_v2.md",
    "analyst.md",
    "extractor.md",
    "gap_analysis.md",
    "planner.md",
    "reviewer.md",
    "scout.md",
    "search_agent.md",
    "search_agent_v2.md",
    "search_agent_v3.md",
    "source_selection.md",
    "source_selection_v3.md",
    "source_selection_v4.md",
    "synthesizer.md",
    "v2_evidence_analyst.md",
    "v2_evidence_analyst_v9.md",
    "v2_initial_planner.md",
    "v2_initial_planner_v2.md",
    "v2_scout.md",
    "v2_scout_v2.md",
    "v2_scout_v3.md",
    "v2_scout_v4.md",
    "v2_scout_v5.md",
)


def _resource_root() -> Traversable:
    if getattr(sys, "frozen", False):
        from researchassistant.runtime.application_runtime import (
            _default_source_root,
            source_directory,
        )

        return source_directory(_default_source_root()) / "researchassistant"
    return files("researchassistant")


def prompt_directory() -> Traversable:
    return _resource_root().joinpath("prompts")


def prompt_resource(name: str) -> Traversable:
    if name not in PROMPT_NAMES:
        raise ValueError(f"unknown executable prompt: {name}")
    return prompt_directory().joinpath(name)


def pdf_font_resource() -> Traversable:
    return _resource_root().joinpath("evidence/fonts/unifont-15.0.01.ttf")


def retrieval_directory() -> Traversable:
    return _resource_root().joinpath("resources/retrieval")
