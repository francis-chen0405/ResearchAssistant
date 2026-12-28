"""Check capture identity against explicit identifiers without matching cited works."""

from __future__ import annotations

import re
from urllib.parse import unquote, urlsplit

from researchassistant.contracts.discovery_v2 import normalize_doi
from researchassistant.contracts.v3_pursuit import Target

_IDS = ("doi", "pmid", "pmcid", "openalex")
_STOP = re.compile(
    r"^(?:#{1,6}\s*)?(?:references|bibliography|literature cited|works cited|"
    r"abstract|introduction|background)\s*[:.]?\s*$",
    re.I,
)
_LABEL = re.compile(
    r"(?:^|(?<=[;|\t])\s*)(doi|pmid|pmcid|openalex)\s*[:=]\s*"
    r"(https?://(?:doi\.org|dx\.doi\.org)/[^\s|]+|"
    r"10\.\d{4,9}/[^\s|]+|PMC\d+|W\d+|\d+)",
    re.I,
)
_NOTICE = re.compile(
    r"^(?:correction(?:\s+to)?|corrigendum|erratum|retraction(?:\s+of)?|"
    r"commentary\s+on|(?:an?\s+)?replication\s+of|response\s+to|editorial\s+on)"
    r"(?:\s*[:.\-–—]|\s*$|\s+)",
    re.I,
)


def _identifier(kind: str, value: str) -> str | None:
    if kind == "doi":
        try:
            return normalize_doi(value)
        except ValueError:
            return None
    patterns = {
        "pmid": r"[1-9]\d{0,11}",
        "pmcid": r"PMC[1-9]\d{0,11}",
        "openalex": r"W[1-9]\d{0,19}",
    }
    value = value.upper()
    return value if re.fullmatch(patterns[kind], value) else None


def _url_id(url: str | None) -> tuple[str, str] | None:
    if not url:
        return None
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in ("http", "https") or parsed.username or parsed.password:
            return None
        host, path = (parsed.hostname or "").lower(), unquote(parsed.path)
        if host in ("doi.org", "dx.doi.org"):
            value = _identifier("doi", path.lstrip("/"))
            return ("doi", value) if value else None
        for domain, kind, pattern in (
            ("pubmed.ncbi.nlm.nih.gov", "pmid", r"/([1-9]\d{0,11})/?"),
            ("pmc.ncbi.nlm.nih.gov", "pmcid", r"/articles/(PMC[1-9]\d{0,11})(?:/.*)?"),
            (
                "www.ncbi.nlm.nih.gov",
                "pmcid",
                r"/pmc/articles/(PMC[1-9]\d{0,11})(?:/.*)?",
            ),
            ("openalex.org", "openalex", r"/(W[1-9]\d{0,19})/?"),
            ("api.openalex.org", "openalex", r"/works/(W[1-9]\d{0,19})/?"),
            (
                "content.openalex.org",
                "openalex",
                r"/works/(W[1-9]\d{0,19})\.(?:pdf|grobid-xml)",
            ),
        ):
            if host == domain and (match := re.fullmatch(pattern, path, re.I)):
                value = _identifier(kind, match[1])
                return (kind, value) if value else None
    except ValueError:
        return None
    return None


def _title(value: str) -> str:
    return " ".join(re.findall(r"\w+", value.casefold()))


def capture_identity_conflict(
    target: Target, *, requested_url: str, resolved_url: str, text: str
) -> str | None:
    """Return a stable conflict reason, or None when no contradiction is observed.

    Absence of a conflict does not establish identity. Only exact identifier
    URLs and labeled front matter are inspected. References and prose are excluded.
    The caller still owns URL validation and the capture trust boundary.
    """
    identifiers: dict[str, set[str]] = {kind: set() for kind in _IDS}
    for kind in _IDS:
        value = getattr(target, kind)
        if value and (normalized := _identifier(kind, value)):
            identifiers[kind].add(normalized)
    for url in (target.url, *target.alternate_urls, requested_url, resolved_url):
        if pair := _url_id(url):
            identifiers[pair[0]].add(pair[1])
    for kind in _IDS:
        if len(identifiers[kind]) > 1:
            return f"conflicting_{kind}"

    lines = text[:2500].splitlines()[:30]
    for line in lines:
        line = re.sub(r"^\s*(?:#{1,6}\s*)?", "", line).strip()
        if _STOP.fullmatch(line):
            break
        # A labeled field must start the line. In particular, citation prose
        # containing a DOI is not a document identifier.
        if not re.match(r"^(?:doi|pmid|pmcid|openalex)\s*[:=]", line, re.I):
            continue
        for match in _LABEL.finditer(line):
            kind = match[1].lower()
            value = _identifier(kind, match[2].rstrip(".,;"))
            if value:
                identifiers[kind].add(value)
                if len(identifiers[kind]) > 1:
                    return f"conflicting_{kind}"

    heading = next(
        (re.sub(r"^\s*(?:#{1,6}\s*)?", "", line).strip() for line in lines if line.strip()),
        "",
    )
    if _NOTICE.match(heading) and not (target.title and _title(heading) == _title(target.title)):
        return "different_document_type"
    return None
