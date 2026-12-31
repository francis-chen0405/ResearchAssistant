"""Seal document provenance into the exact capture map."""

import re
from typing import Literal

from researchassistant.contracts.scraping import MappedResponse
from researchassistant.contracts.v3_capture import (
    CapturedDocument,
    DocumentProvenance,
    MappedSnapshot,
)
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


_SECTION_NUMBER = re.compile(r"^\s*(?:\d+(?:\.\d+)*[.)]?|[ivxlcdm]+[.)])\s+", re.I)
_END_SECTIONS = {
    "references",
    "bibliography",
    "footnotes",
    "acknowledgements",
    "acknowledgments",
}
_NON_BODY = {
    "abstract",
    "keywords",
    "key words",
    "article contents",
    "information",
    "topics structure",
    "topic(s)",
    "subtopic(s)",
    "impact statement",
    "funding",
    "competing interests",
    "conflict of interest statement",
    "open peer review",
}


def document_access(
    response: MappedResponse | CapturedDocument,
) -> Literal["full_text", "abstract_only", "excerpt_only"]:
    """Classify observed document structure without inferring missing sections."""
    if response.mapping.total_pages:
        return "full_text"
    headings = {
        _SECTION_NUMBER.sub("", response.text[b.start : b.end].strip()).casefold().strip(" .:")
        for b in response.mapping.blocks
        if b.kind == "heading"
    }
    # Structured abstracts can also contain body-like headings, so require
    # substantial article sections as well as a separate abstract summary.
    section = ""
    introduction = False
    body_section = False
    abstract_summary = False
    section_words: dict[str, int] = {}
    for block in response.mapping.blocks:
        if block.kind == "heading":
            section = (
                _SECTION_NUMBER.sub("", response.text[block.start : block.end].strip())
                .casefold()
                .strip(" .:")
            )
            if section in _END_SECTIONS:
                break
        elif block.kind == "paragraph":
            words = len(response.text[block.start : block.end].split())
            if section == "abstract" and words:
                abstract_summary = True
            if section in {"methods", "materials and methods", "results", "discussion"}:
                section_words[section] = section_words.get(section, 0) + words
            if words < 30:
                continue
            if section == "introduction":
                introduction = True
            elif introduction and section and section not in _NON_BODY:
                body_section = True
    if (introduction and body_section) or (
        abstract_summary and sum(words >= 60 for words in section_words.values()) >= 3
    ):
        return "full_text"
    if (
        "abstract" not in headings
        and headings
        & {
            "methods",
            "materials and methods",
            "results",
            "discussion",
            "conclusion",
            "conclusions",
        }
        and any(b.kind == "paragraph" for b in response.mapping.blocks)
    ):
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
