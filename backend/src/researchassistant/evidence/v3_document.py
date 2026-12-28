"""Seal document provenance into the exact capture map."""

from typing import Literal

from researchassistant.contracts.scraping import MappedResponse
from researchassistant.contracts.v3_capture import DocumentProvenance, MappedSnapshot
from researchassistant.contracts.v3_common import fingerprint
from researchassistant.contracts.v3_pursuit import Target


def captured_target(snapshot: MappedSnapshot) -> Target:
    """Use only identifiers sealed in this capture to resolve its work."""
    doc = snapshot.mapping.document
    return Target(
        url=str(snapshot.source_url),
        doi=doc.doi if doc else None,
        pmid=doc.pmid if doc else None,
        pmcid=doc.pmcid if doc else None,
        openalex=doc.openalex if doc else None,
    )


def document_access(
    response: MappedResponse,
) -> Literal["full_text", "abstract_only", "excerpt_only"]:
    """Classify observed document structure without inferring missing sections."""
    if response.mapping.total_pages:
        return "full_text"
    headings = {
        response.text[b.start : b.end].strip().casefold().strip(" .:")
        for b in response.mapping.blocks
        if b.kind == "heading"
    }
    if headings & {
        "methods",
        "materials and methods",
        "results",
        "discussion",
        "conclusions",
    }:
        if any(b.kind == "paragraph" for b in response.mapping.blocks):
            return "full_text"
    if "abstract" in headings:
        return "abstract_only"
    return "excerpt_only"


def annotate_response(
    response: MappedResponse,
    target: Target,
    *,
    access: Literal["full_text", "abstract_only", "excerpt_only"],
    version: Literal["published", "accepted", "submitted", "unknown"],
    route: str,
    origins: tuple[str, ...] = (),
) -> MappedResponse:
    document = DocumentProvenance(
        doi=target.doi,
        pmid=target.pmid,
        pmcid=target.pmcid,
        openalex=target.openalex,
        urls=tuple(
            dict.fromkeys(
                u for u in (response.resolved_url, target.url, *target.alternate_urls) if u
            )
        )[:100],
        origins=tuple(dict.fromkeys((*target.origins, *origins))),
        version=version,
        access=access,
        route=route,
    )
    mapping = response.mapping.model_copy(update={"document": document})
    return MappedResponse.model_validate(
        response.model_copy(update={"mapping": mapping, "map_sha256": fingerprint(mapping)})
    )
