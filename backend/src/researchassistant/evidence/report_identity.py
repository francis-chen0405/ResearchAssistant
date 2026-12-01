"""Conservative captured-report comparisons, independent of discovery titles."""

from __future__ import annotations

import re
import unicodedata

from researchassistant.contracts.models import SourceSnapshot
from researchassistant.evidence.evidence_core import validate_snapshot_integrity


def _format_key(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def report_cover_key(text: str) -> str | None:
    """Require a substantial dated cover, bounded by actual captured page markers."""
    cover = re.match(r"\s*Page\s+1\s*\n(.*?)^\s*Page\s+2\s*$", text[:6000], re.M | re.S)
    if cover is None:
        return None
    value = _format_key(cover[1])
    if len(value.split()) < 20 or not re.search(r"\b(?:19|20)\d{2}\b", value):
        return None
    # Identical covers can precede revised editions; retain explicit revision labels.
    versions = re.findall(r"(?im)^\s*(?:version|revision|revised)\s+([^\n]{1,80})", text[:6000])
    return value + "\n" + "\n".join(_format_key(version) for version in versions)


def captured_body_key(snapshot: SourceSnapshot) -> tuple[str, str] | None:
    """Permit incomplete copies only with matching substantive dated report covers.

    Whitespace differences are harmless. Changed words, numbers, punctuation or
    extra captured content remain distinct and may only receive a lineage warning.
    """
    validate_snapshot_integrity(snapshot)
    # Keep case, symbols and numeric notation exact; NFKC can change 10² to 102.
    body = " ".join(snapshot.normalized_text.split())
    if not snapshot.truncated:
        return "complete", body
    cover = report_cover_key(snapshot.normalized_text)
    if cover is None or snapshot.word_count < 1000:
        return None
    return "report:" + cover, body


def same_captured_body(first: SourceSnapshot, second: SourceSnapshot) -> bool:
    a, b = captured_body_key(first), captured_body_key(second)
    return a is not None and a == b


def matching_report_covers(first: SourceSnapshot, second: SourceSnapshot) -> bool:
    """Disclose likely report copies; this is deliberately insufficient for skipping."""
    validate_snapshot_integrity(first)
    validate_snapshot_integrity(second)
    cover = report_cover_key(first.normalized_text)
    if cover is None or cover != report_cover_key(second.normalized_text):
        return False

    # The cover alone is insufficient: require near-identical captured report prose.
    def shingles(text: str) -> set[tuple[str, ...]]:
        words = _format_key(text).split()
        return {tuple(words[index : index + 5]) for index in range(len(words) - 4)}

    a, b = shingles(first.normalized_text), shingles(second.normalized_text)
    return min(len(a), len(b)) >= 100 and len(a & b) / max(len(a), len(b)) >= 0.97
