"""Bounded citation request descriptions and offline parsers. No transport or credentials."""

from __future__ import annotations

import json
import re
from urllib.parse import quote
from xml.etree import ElementTree

from researchassistant.contracts.v3_lookup import Lookup
from researchassistant.contracts.v3_pursuit import Target
from researchassistant.evidence.v3_originals import Bibliography, resolve_exact


def endpoint(q: Lookup) -> tuple[str, dict[str, str]]:
    s = q.seed
    if q.provider == "openalex" and (s.openalex or (q.relation == "exact" and s.doi)):
        base = "https://api.openalex.org/works"
        if q.relation == "exact":
            identity = s.openalex or "https://doi.org/" + s.doi
            return f"{base}/{quote(identity, safe='')}", {
                "select": "id,doi,title,ids,primary_location"
            }
        if q.relation == "citing":
            return base, {
                "filter": f"cites:{s.openalex}",
                "select": "id,doi,title,ids,primary_location,referenced_works",
                "per_page": "50",
            }
        if q.relation in {"cited", "related"}:
            field = "referenced_works" if q.relation == "cited" else "related_works"
            return f"{base}/{s.openalex}", {"select": f"id,{field}"}
    if q.provider == "crossref" and q.relation == "exact":
        params = {"select": "DOI,title,author,published", "rows": "20"}
        if s.doi:
            params["filter"] = f"doi:{s.doi}"
        elif s.title and s.first_author and s.year:
            params["query.bibliographic"] = f"{s.title} {s.first_author} {s.year}"
        else:
            raise ValueError("missing exact identity")
        return "https://api.crossref.org/works", params
    if q.provider == "opencitations" and q.relation in {"citing", "cited"}:
        ident = f"doi:{s.doi}" if s.doi else f"pmid:{s.pmid}" if s.pmid else None
        if ident:
            name = "citations" if q.relation == "citing" else "references"
            return (
                f"https://api.opencitations.net/index/v2/{name}/{quote(ident, safe=':/')}",
                {},
            )
    if q.provider == "semantic_scholar" and q.relation == "related" and s.semantic_scholar:
        return (
            f"https://api.semanticscholar.org/recommendations/v1/papers/forpaper/{s.semantic_scholar}",
            {"fields": "paperId,externalIds,title,year", "limit": "50"},
        )
    if q.provider == "semantic_scholar" and q.relation in {"citing", "cited"}:
        ident = s.semantic_scholar or (f"DOI:{s.doi}" if s.doi else None)
        if ident:
            name = "citations" if q.relation == "citing" else "references"
            return (
                f"https://api.semanticscholar.org/graph/v1/paper/{quote(ident, safe=':')}/{name}",
                {
                    "fields": "paperId,externalIds,title,year,authors,contexts,intents",
                    "limit": "50",
                },
            )
    if q.provider == "pubmed" and q.relation in {"citing", "cited"} and (s.pmid or s.pmcid):
        db = "pubmed" if s.pmid else "pmc"
        links = {
            ("pubmed", "citing"): "pubmed_pubmed_citedin",
            ("pubmed", "cited"): "pubmed_pubmed_refs",
            ("pmc", "citing"): "pmc_pmc_citedby",
            ("pmc", "cited"): "pmc_pmc_cites",
        }
        return "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/elink.fcgi", {
            "dbfrom": db,
            "linkname": links[db, q.relation],
            "id": s.pmid or s.pmcid[3:],
            "retmode": "xml",
        }
    raise ValueError("unsupported provider, relation or identifier")


def _openalex_id(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(
        r"https://openalex\.org/W[1-9]\d{0,19}", value
    ):
        raise ValueError("invalid OpenAlex identity")
    return value.rsplit("/", 1)[-1]


def _oc_ids(value: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for token in value.split():
        if ":" not in token:
            raise ValueError("invalid identifier")
        key, item = token.split(":", 1)
        if key in result and result[key] != item:
            raise ValueError("conflicting identifiers")
        result[key] = item
    return result


def _openalex_target(row: dict[str, object]) -> Target:
    ids = row.get("ids") or {}
    if not isinstance(ids, dict):
        raise ValueError("invalid identifiers")
    doi = row.get("doi")
    if ids.get("doi") and doi and Target(doi=ids["doi"]).doi != Target(doi=doi).doi:
        raise ValueError("conflicting DOI")
    location = row.get("primary_location") or {}
    url = location.get("landing_page_url") if isinstance(location, dict) else None
    return Target(
        openalex=_openalex_id(row.get("id")),
        doi=doi or ids.get("doi"),
        title=row.get("title"),
        url=url,
        pmid=(ids.get("pmid") or "").rsplit("/", 1)[-1] or None,
        pmcid=(ids.get("pmcid") or "").rsplit("/", 1)[-1] or None,
    )


def _unique(items: list[Target]) -> tuple[Target, ...]:
    out: list[Target] = []
    owners: dict[str, int] = {}
    for item in items:
        if not item.aliases:
            raise ValueError("missing identity")
        matches = {owners[k] for k in item.aliases if k in owners}
        if len(matches) > 1:
            raise ValueError("ambiguous identifier bridge")
        index = next(iter(matches), len(out))
        if matches:
            previous = out[index]
            if any(
                getattr(previous, k)
                and getattr(item, k)
                and getattr(previous, k) != getattr(item, k)
                for k in ("doi", "openalex", "pmid", "pmcid", "semantic_scholar")
            ):
                raise ValueError("contradictory aliases")
            out[index] = Target.model_validate(
                item.model_dump(exclude_none=True) | previous.model_dump(exclude_none=True)
            )
        else:
            out.append(item)
        owners.update(dict.fromkeys(item.aliases, index))
    return tuple(out[:50])


def parse(q: Lookup, body: bytes) -> tuple[Target, ...]:
    endpoint(q)
    if len(body) > 2_000_000:
        raise ValueError("oversized response")
    if q.provider == "pubmed":
        try:
            if b"<!ENTITY" in body.upper():
                raise ValueError("XML entities are prohibited")
            root = ElementTree.fromstring(body)
            linkset = root.find("LinkSet")
            if (
                root.tag != "eLinkResult"
                or linkset is None
                or len(root.findall("LinkSet")) != 1
                or [x.text for x in linkset.findall("IdList/Id")]
                != [q.seed.pmid or q.seed.pmcid[3:]]
                or root.find(".//ERROR") is not None
            ):
                raise ValueError("mismatched PubMed response")
            expected = endpoint(q)[1]["linkname"]
            items = []
            for block in linkset.findall("LinkSetDb"):
                if block.findtext("LinkName") != expected:
                    raise ValueError("mismatched PubMed relation")
                for link in block.findall("Link/Id"):
                    v = link.text or ""
                    items.append(Target(pmid=v) if q.seed.pmid else Target(pmcid="PMC" + v))
            return _unique(items)
        except ElementTree.ParseError as exc:
            raise ValueError("malformed PubMed response") from exc
    try:
        data = json.loads(body)
        items: list[Target] = []
        if q.provider == "openalex":
            if not isinstance(data, dict):
                raise ValueError("malformed OpenAlex response")
            if q.relation == "exact":
                items = [_openalex_target(data)]
                found = items[0]
                if (
                    q.seed.openalex
                    and found.openalex != q.seed.openalex
                    or q.seed.doi
                    and found.doi != q.seed.doi
                ):
                    raise ValueError("mismatched OpenAlex identity")
            elif q.relation in {"cited", "related"}:
                if _openalex_id(data.get("id")) != q.seed.openalex:
                    raise ValueError("mismatched OpenAlex seed")
                field = "referenced_works" if q.relation == "cited" else "related_works"
                if not isinstance(data.get(field), list):
                    raise ValueError("missing relation")
                items = [Target(openalex=_openalex_id(v)) for v in data[field]]
            else:
                if not isinstance(data.get("results"), list):
                    raise ValueError("missing results")
                for row in data["results"]:
                    refs = row.get("referenced_works")
                    if not isinstance(refs, list) or q.seed.openalex not in [
                        _openalex_id(v) for v in refs
                    ]:
                        raise ValueError("citing record does not reference seed")
                    items.append(_openalex_target(row))
        elif q.provider == "crossref":
            rows = data["message"]["items"]
            if not isinstance(rows, list):
                raise ValueError("invalid Crossref items")
            if not q.seed.doi and data["message"].get("total-results", len(rows) + 1) > len(rows):
                raise ValueError("incomplete title results")
            candidates = []
            for i, row in enumerate(rows):
                authors = row.get("author") or []
                author = (
                    " ".join(str(authors[0].get(k, "")) for k in ("given", "family")).strip()
                    if authors
                    else None
                )
                date = row.get("published", {}).get("date-parts", [[]])[0]
                candidates.append(
                    Bibliography(
                        record_id=str(i),
                        doi=row.get("DOI"),
                        title=(row.get("title") or [None])[0],
                        first_author=author,
                        year=date[0] if date else None,
                    )
                )
            s = q.seed
            match = resolve_exact(
                Bibliography(
                    record_id="seed",
                    doi=s.doi,
                    title=s.title,
                    first_author=s.first_author,
                    year=s.year,
                ),
                tuple(candidates),
            )
            if match:
                items.append(
                    Target(
                        doi=match.doi,
                        title=match.title,
                        first_author=match.first_author,
                        year=match.year,
                    )
                )
        elif q.provider == "opencitations":
            if not isinstance(data, list):
                raise ValueError("malformed citation list")
            source = "citing" if q.relation == "citing" else "cited"
            for row in data:
                opposite = "cited" if source == "citing" else "citing"
                seed_ids = _oc_ids(row[opposite])
                if (
                    q.seed.doi
                    and seed_ids.get("doi") != q.seed.doi
                    or q.seed.pmid
                    and seed_ids.get("pmid") != q.seed.pmid
                ):
                    raise ValueError("mismatched OpenCitations seed")
                ids = _oc_ids(row[source])
                items.append(Target(doi=ids.get("doi"), pmid=ids.get("pmid")))
        elif q.provider == "semantic_scholar":
            rows = data["recommendedPapers"] if q.relation == "related" else data["data"]
            name = "citingPaper" if q.relation == "citing" else "citedPaper"
            for row in rows:
                paper = row if q.relation == "related" else row[name]
                if q.relation != "related" and any(
                    not isinstance(row.get(k, []), list) for k in ("contexts", "intents")
                ):
                    raise ValueError("invalid context or intent")
                ids = paper.get("externalIds") or {}
                items.append(
                    Target(
                        semantic_scholar=paper.get("paperId"),
                        doi=ids.get("DOI"),
                        pmid=ids.get("PubMed"),
                        pmcid=ids.get("PubMedCentral"),
                        title=paper.get("title"),
                        year=paper.get("year"),
                    )
                )
        return _unique(items)
    except (
        KeyError,
        TypeError,
        IndexError,
        json.JSONDecodeError,
        AttributeError,
    ) as exc:
        raise ValueError("malformed provider response") from exc
