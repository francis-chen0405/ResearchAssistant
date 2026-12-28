"""Bounded NCBI response adapters. Transport, authorization and billing belong to the caller.

BioC PMC supplies the Open Access subset and author manuscript collection. An
article's inclusion does not itself establish unrestricted reuse rights.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from hashlib import sha256
from typing import Literal
from xml.etree import ElementTree as ET

from researchassistant.contracts.v3_capture import (
    MAX_TEXT_BYTES,
    Block,
    CapturedDocument,
    CaptureMap,
    CapturePolicy,
)
from researchassistant.contracts.v3_pursuit import Target

MAX_RESPONSE = 16 * 1024 * 1024
PUBMED = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
BIOC = "https://www.ncbi.nlm.nih.gov/research/bionlp/RESTful/pmcoa.cgi/BioC_json"
IDCONV = "https://pmc.ncbi.nlm.nih.gov/tools/idconv/api/v1/articles/"


PassageKind = Literal["heading", "paragraph", "caption", "footnote"]


class NCBIResponseError(ValueError):
    """Malformed, unavailable or contradictory NCBI data. Never retry blindly."""


@dataclass(frozen=True)
class NCBICapture:
    target: Target
    document: CapturedDocument | None
    access: Literal["abstract_only", "full_text", "excerpt_only"]
    source_url: str


def endpoint(
    target: Target,
    kind: Literal["pubmed", "bioc", "idconv"],
    *,
    api_key: str | None = None,
    tool: str | None = None,
    email: str | None = None,
) -> tuple[str, dict[str, str]]:
    """Return a fixed upstream and bounded public-ID parameters, without claim text.

    API keys belong only on E-utilities. ID conversion requires an explicitly
    configured application name and maintainer email.
    """
    if target.pmid and not re.fullmatch(r"[1-9][0-9]{0,11}", target.pmid):
        raise ValueError("invalid PMID")
    if target.pmcid and not re.fullmatch(r"PMC[1-9][0-9]{0,11}", target.pmcid):
        raise ValueError("invalid PMCID")
    if kind == "pubmed" and target.pmid:
        params = {
            "db": "pubmed",
            "id": target.pmid,
            "retmode": "xml",
            "tool": "researchassistant",
        }
        if tool and re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", tool):
            params["tool"] = tool
        if email and re.fullmatch(r"[^\s@,]{1,128}@[^\s@,]{1,128}\.[^\s@,]{2,30}", email):
            params["email"] = email
        if api_key:
            params["api_key"] = api_key
        return PUBMED, params
    if kind == "bioc" and target.pmcid:
        return f"{BIOC}/{target.pmcid}/unicode", {}
    if kind == "idconv" and (identifier := target.pmcid or target.pmid or target.doi):
        if not tool or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", tool):
            raise ValueError("NCBI ID conversion requires a configured tool name")
        if not email or not re.fullmatch(r"[^\s@,]{1,128}@[^\s@,]{1,128}\.[^\s@,]{2,30}", email):
            raise ValueError("NCBI ID conversion requires a configured maintainer email")
        return IDCONV, {
            "ids": identifier,
            "format": "json",
            "tool": tool,
            "email": email,
        }
    raise ValueError("NCBI route requires a supported identifier")


def _bounded(body: bytes) -> None:
    if not body or len(body) > MAX_RESPONSE:
        raise NCBIResponseError("empty or oversized NCBI response")


def _json(body: bytes) -> object:
    _bounded(body)
    try:
        return json.loads(body)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise NCBIResponseError("invalid NCBI JSON") from exc


def _merge(target: Target, ids: dict[str, str], title: str | None = None) -> Target:
    data = target.model_dump()
    for name, value in ids.items():
        if not value:
            continue
        if name == "doi":
            try:
                value = Target(doi=value).doi or ""
            except ValueError as exc:
                raise NCBIResponseError("invalid NCBI DOI") from exc
        if data.get(name) and data[name] != value:
            raise NCBIResponseError("conflicting NCBI identifier")
        data[name] = value
    if title and not data.get("title"):
        data["title"] = title[:1024]
    try:
        return Target.model_validate(data)
    except ValueError as exc:
        raise NCBIResponseError("invalid NCBI identifier") from exc


def parse_idconv(body: bytes, target: Target) -> Target:
    result = _json(body)
    records = result.get("records") if isinstance(result, dict) else None
    if not isinstance(records, list) or len(records) != 1 or not isinstance(records[0], dict):
        raise NCBIResponseError("missing or ambiguous NCBI identifier record")
    record = records[0]
    if record.get("status") == "error" or record.get("errmsg"):
        raise NCBIResponseError("NCBI identifier not found")
    requested = target.pmcid or target.pmid or target.doi
    if not requested or str(record.get("requested-id", "")).casefold() != requested.casefold():
        raise NCBIResponseError("NCBI requested identifier mismatch")
    ids = {k: str(record[k]) for k in ("pmid", "pmcid", "doi") if record.get(k)}
    if not ids:
        raise NCBIResponseError("NCBI identifier mapping absent")
    return _merge(target, ids)


def _text(node: ET.Element | None) -> str:
    return "".join(node.itertext()).strip() if node is not None else ""


def _document(
    body: bytes,
    parts: list[tuple[str, str | None, PassageKind]],
    policy: CapturePolicy,
    parser: str,
) -> CapturedDocument | None:
    """Join independent passages. Offsets refer only to the retained original text."""
    blocks: list[Block] = []
    chunks: list[str] = []
    size = byte_size = words = 0
    losses: list[str] = []
    for value, section, kind in parts:
        if not value.strip():
            continue
        if len(blocks) == 20_000:
            losses.append("passage_limit")
            break
        separator = 2 if chunks else 0
        remaining = MAX_TEXT_BYTES - byte_size - separator
        remaining_words = policy.max_words - words
        if remaining <= 0 or remaining_words <= 0:
            losses.append("text_limit")
            break
        if len(value.encode()) > remaining or len(value.split()) > remaining_words:
            prefix = value.encode()[:remaining].decode("utf-8", "ignore")
            if len(prefix) < len(value) and prefix and not value[len(prefix)].isspace():
                prefix = re.sub(r"\S+$", "", prefix)
            matches = list(re.finditer(r"\S+", prefix))
            value = (
                prefix[: matches[min(len(matches), remaining_words) - 1].end()] if matches else ""
            )
            losses.append("text_limit")
        if not value.strip():
            break
        start = size + separator
        chunks.append(value)
        size = start + len(value)
        byte_size += separator + len(value.encode())
        words += len(value.split())
        blocks.append(Block(start=start, end=size, section=section, kind=kind))
        if losses:
            break
    if not chunks:
        return None
    text = "\n\n".join(chunks)
    mapping = CaptureMap(
        parser=parser,
        policy=policy,
        source_sha256=sha256(body).hexdigest(),
        text_sha256=sha256(text.encode()).hexdigest(),
        total_pages=0,
        extracted_pages=(),
        prescan_pages=(),
        outline_nodes=0,
        sampled=False,
        blocks=tuple(blocks),
        omissions=(),
        losses=tuple(losses),
    )
    return CapturedDocument.seal(text, mapping)


def parse_pubmed(body: bytes, target: Target, policy: CapturePolicy) -> NCBICapture:
    _bounded(body)
    if not target.pmid:
        raise NCBIResponseError("PubMed requires a PMID")
    # NCBI may include an external DTD declaration. ElementTree never fetches
    # it. Disallow internal subsets and entity declarations altogether.
    if b"\x00" in body or re.search(rb"<!\s*ENTITY|<!\s*DOCTYPE[^>]*\[", body, re.I):
        raise NCBIResponseError("unsafe PubMed XML")
    try:
        root = ET.fromstring(body)
    except (ET.ParseError, ValueError, RecursionError) as exc:
        raise NCBIResponseError("invalid PubMed XML") from exc
    articles = [root] if root.tag == "PubmedArticle" else root.findall("./PubmedArticle")
    if len(articles) != 1:
        raise NCBIResponseError("missing or ambiguous PubMed article")
    article = articles[0]
    pmid = _text(article.find("./MedlineCitation/PMID"))
    if pmid != target.pmid:
        raise NCBIResponseError("PubMed PMID mismatch")
    ids = {"pmid": pmid}
    for item in article.findall("./PubmedData/ArticleIdList/ArticleId"):
        name = {"doi": "doi", "pmc": "pmcid", "pubmed": "pmid"}.get(item.get("IdType", ""))
        value = _text(item)
        if name and value:
            if name in ids and ids[name] != value:
                raise NCBIResponseError("conflicting PubMed article identifiers")
            ids[name] = value
    title = _text(article.find("./MedlineCitation/Article/ArticleTitle"))
    resolved = _merge(target, ids, title)
    parts = []
    for abstract in article.findall("./MedlineCitation/Article/Abstract/AbstractText"):
        label = abstract.get("Label", "").strip()[:256] or "Abstract"
        parts.append((_text(abstract), label, "paragraph"))
    return NCBICapture(
        resolved,
        _document(body, parts, policy, "plain/ncbi-pubmed-xml-v1"),
        "abstract_only",
        f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
    )


def parse_bioc(body: bytes, target: Target, policy: CapturePolicy) -> NCBICapture:
    if not target.pmcid:
        raise NCBIResponseError("BioC requires a PMCID")
    result = _json(body)
    collections = result if isinstance(result, list) else [result]
    documents = []
    for collection in collections:
        if isinstance(collection, dict) and isinstance(collection.get("documents"), list):
            documents.extend(collection["documents"])
    if len(documents) != 1 or not isinstance(documents[0], dict):
        raise NCBIResponseError("missing or ambiguous BioC document")
    doc = documents[0]
    passages = doc.get("passages")
    if not isinstance(passages, list) or len(passages) > 20_000:
        raise NCBIResponseError("invalid BioC passages")
    ids: dict[str, str] = {}
    doc_id = str(doc.get("id", ""))
    if re.fullmatch(r"PMC[1-9][0-9]*", doc_id):
        ids["pmcid"] = doc_id
    for infons in [
        doc.get("infons"),
        *(p.get("infons") for p in passages if isinstance(p, dict)),
    ]:
        if not isinstance(infons, dict):
            continue
        for key, name in (
            ("article-id_pmc", "pmcid"),
            ("article-id_pmid", "pmid"),
            ("article-id_doi", "doi"),
        ):
            value = infons.get(key)
            if isinstance(value, str) and value:
                if name in ids and ids[name].casefold() != value.casefold():
                    raise NCBIResponseError("conflicting BioC identifiers")
                ids[name] = value
    # BioC PMC document IDs may be numeric PMCID suffixes.
    if not ids.get("pmcid") and doc_id == target.pmcid[3:]:
        ids["pmcid"] = target.pmcid
    if ids.get("pmcid") != target.pmcid:
        raise NCBIResponseError("BioC PMCID mismatch")
    resolved = _merge(target, ids)
    parts: list[tuple[str, str | None, PassageKind]] = []
    full = False
    section = None
    for p in passages:
        if not isinstance(p, dict) or not isinstance(p.get("text"), str):
            continue
        value = p["text"]
        infons = p.get("infons") if isinstance(p.get("infons"), dict) else {}
        section_type = str(infons.get("section_type", "")).upper()
        passage_type = str(infons.get("type", "")).lower()
        if section_type in {
            "TITLE",
            "ABSTRACT",
            "INTRO",
            "INTRODUCTION",
            "METHODS",
            "RESULTS",
            "DISCUSS",
            "DISCUSSION",
            "CONCL",
            "CONCLUSION",
            "BACKGROUND",
        }:
            section = section_type
        kind: PassageKind
        if passage_type == "title" or section_type == "TITLE":
            kind = "heading"
        elif passage_type in {"table_caption", "fig_caption", "caption"}:
            kind = "caption"
        elif passage_type in {"table_footnote", "footnote"}:
            kind = "footnote"
        elif passage_type in {"section_title", "heading"}:
            kind = "heading"
            if value.strip():
                section = value.strip()[:256]
        else:
            kind = "paragraph"
        if (
            section_type
            in {
                "INTRO",
                "INTRODUCTION",
                "METHODS",
                "RESULTS",
                "DISCUSS",
                "DISCUSSION",
                "CONCL",
                "CONCLUSION",
                "BACKGROUND",
            }
            and value.strip()
            and kind == "paragraph"
        ):
            full = True
        if (
            passage_type in {"paragraph", "p"}
            and section_type not in {"", "TITLE", "ABSTRACT", "REF", "REFERENCES"}
            and value.strip()
        ):
            full = True
        parts.append((value, section, kind))
    document = _document(body, parts, policy, "plain/ncbi-bioc-json-v1")
    return NCBICapture(
        resolved,
        document,
        "full_text" if full else "excerpt_only",
        f"https://pmc.ncbi.nlm.nih.gov/articles/{target.pmcid}/",
    )
