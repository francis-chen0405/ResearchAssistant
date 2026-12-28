"""Conservative identity and overlap signals for V3 recommendations."""

import re
from collections import defaultdict
from collections.abc import Mapping
from uuid import UUID

from researchassistant.contracts.model_contracts import SourceSnapshot
from researchassistant.contracts.v3_capture import MappedSnapshot
from researchassistant.contracts.v3_common import digest
from researchassistant.evidence.report_identity import captured_body_key
from researchassistant.evidence.shared_data import DATA_FAMILY_PREFIX
from researchassistant.evidence.study_lineage import StudyLineageNotice
from researchassistant.evidence.v3_work_identity import _identifier, _url_id

_TRIAL_REGISTRATION = re.compile(
    r"(?im)^\s*(?:trial registration|clinical trial registration|registration number)\s*[:\-]\s*"
    r"(?:ClinicalTrials\.gov\s*[:\-]?\s*)?(NCT\d{8})\b"
)
_REFERENCES = re.compile(r"(?im)^\s*(?:references|bibliography|works cited)\s*$")


def registered_study(snapshot: SourceSnapshot, *, primary_outcome: bool) -> str | None:
    """Recognize an explicit registration of the source's own trial.

    A DOI, citation or trial ID in a reference list cannot establish a study.
    Multiple registrations remain ambiguous.
    """
    if not primary_outcome:
        return None
    text = _REFERENCES.split(snapshot.normalized_text, maxsplit=1)[0]
    ids = {m.upper() for m in _TRIAL_REGISTRATION.findall(text)}
    return next(iter(ids)) if len(ids) == 1 else None


def version_notices(
    metadata: Mapping[UUID, tuple[str | None, str | None, str]],
) -> tuple[StudyLineageNotice, ...]:
    """Flag possible version links using title, author and captured version.

    Matching metadata is a warning only. Different DOI versions and similar
    titles do not establish independent studies or a confirmed identity.
    """
    groups: dict[tuple[str, str], list[tuple[UUID, str]]] = defaultdict(list)
    for sid, (title, author, version) in metadata.items():
        key = tuple(" ".join(re.findall(r"\w+", x.casefold())) for x in (title or "", author or ""))
        if all(key):
            groups[key].append((sid, version))
    notices = []
    for group in groups.values():
        versions = {v for _, v in group} - {"unknown"}
        if len(group) > 1 and len(versions) > 1:
            notices.append(
                StudyLineageNotice(
                    source_ids=tuple(sid for sid, _ in group),
                    basis="matching_title",
                    explanation=(
                        "Matching title and author with different publication versions "
                        f"({', '.join(sorted(versions))}) may describe the same study. "
                        "Version identity and independent replication remain unverified."
                    ),
                )
            )
    return tuple(notices)


def confirmed_study_count(
    studies: Mapping[UUID, tuple[str, str | None]],
    snapshots: Mapping[UUID, SourceSnapshot],
    data_families: Mapping[UUID, str],
) -> int | None:
    """Count only identified studies, merging confirmed copies and shared data."""
    if not studies or any(not study for _, study in studies.values()):
        return None
    groups = duplicate_groups({sid: work for sid, (work, _) in studies.items()}, snapshots)
    parent = {sid: sid for sid in studies}

    def root(sid: UUID) -> UUID:
        while parent[sid] != sid:
            parent[sid] = parent[parent[sid]]
            sid = parent[sid]
        return sid

    seen: dict[tuple[str, str], UUID] = {}
    for sid, (_, study) in studies.items():
        keys = [("study", study or ""), ("work", groups[sid])]
        family = data_families[sid]
        if family.startswith(DATA_FAMILY_PREFIX):
            keys.append(("data", family))
        for key in keys:
            if key in seen:
                a, b = root(sid), root(seen[key])
                parent[max(a, b)] = min(a, b)
            else:
                seen[key] = sid
    return len({root(sid) for sid in studies})


def duplicate_groups(
    works: Mapping[UUID, str], snapshots: Mapping[UUID, SourceSnapshot]
) -> dict[UUID, str]:
    """Return stable connected components of confirmed publication duplicates."""
    parent = {sid: sid for sid in works}

    def root(sid: UUID) -> UUID:
        while parent[sid] != sid:
            parent[sid] = parent[parent[sid]]
            sid = parent[sid]
        return sid

    def join(a: UUID, b: UUID) -> None:
        x, y = root(a), root(b)
        if x != y:
            parent[max(x, y)] = min(x, y)

    seen: dict[tuple[str, str], UUID] = {}
    for sid, work in sorted(works.items()):
        snapshot = snapshots[sid]
        keys = [("work", work)]
        for url in (snapshot.source_url, snapshot.original_url, snapshot.canonical_url):
            if pair := _url_id(url):
                keys.append(pair)
        if isinstance(snapshot, MappedSnapshot) and snapshot.mapping.document:
            document = snapshot.mapping.document
            for kind in ("doi", "pmid", "pmcid", "openalex"):
                value = getattr(document, kind)
                if value and (normalized := _identifier(kind, value)):
                    keys.append((kind, normalized))
            for url in document.urls:
                if pair := _url_id(url):
                    keys.append(pair)
        if body := captured_body_key(snapshot):
            keys.append(("body", digest(repr(body))))
        for key in keys:
            if key in seen:
                join(sid, seen[key])
            else:
                seen[key] = sid
    return {sid: str(root(sid)) for sid in works}


def overlap_warnings(
    lineage: tuple[StudyLineageNotice, ...], families: Mapping[UUID, str]
) -> dict[UUID, set[str]]:
    """Expose tentative links and registered data reuse without claiming independence."""
    notes: dict[UUID, set[str]] = defaultdict(set)
    for notice in lineage:
        for sid in notice.source_ids:
            notes[sid].add(notice.explanation)
    registered: dict[str, list[UUID]] = defaultdict(list)
    for sid, family in families.items():
        if family.startswith(DATA_FAMILY_PREFIX):
            registered[family].append(sid)
    for family, ids in registered.items():
        if len(ids) > 1:
            anchor = family.removeprefix(DATA_FAMILY_PREFIX)
            for sid in ids:
                notes[sid].add(f"Shared registered data source ({anchor}).")
    return notes
