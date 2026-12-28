"""Bounded parsing of untrusted discovery metadata; never evidence or transport."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from html.parser import HTMLParser
from typing import Any

from researchassistant.contracts.v3_excerpts import (
    DiscoveryExcerpt,
    ExcerptReceipt,
    ExcerptStatus,
)


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style"}:
            self.hidden += 1
        self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"} and self.hidden:
            self.hidden -= 1
        self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(data)


def sanitize_excerpt(value: object, limit: int = 2000) -> str | None:
    if not isinstance(value, str):
        return None
    parser = _Text()
    try:
        parser.feed(value[:16000])
        parser.close()
    except (ValueError, AssertionError):
        return None
    text = re.sub(r"\s+", " ", "".join(parser.parts)).strip()[:limit]
    # A UTF-8 byte ceiling also supplies a conservative token-byte ceiling.
    text = text.encode("utf-8", "replace")[:2000].decode("utf-8", "ignore")
    return text or None


def optional_request_fields(
    provider: str,
    *,
    enabled: bool = False,
    capability_verified: bool = False,
    price_verified: bool = False,
) -> dict[str, Any]:
    """Return optional fields only after the caller verifies entitlement and price."""
    if not (enabled and capability_verified and price_verified):
        return {"extra_snippets": False} if provider == "brave" else {}
    if provider == "brave":
        return {"extra_snippets": True}
    if provider == "exa":
        return {"contents": {"highlights": {"maxCharacters": 500}}}
    return {}


def _abstract(index: object) -> str | None:
    if not isinstance(index, dict) or len(index) > 10000:
        return None
    words: dict[int, str] = {}
    for word, positions in index.items():
        if not isinstance(word, str) or not isinstance(positions, list):
            return None
        for pos in positions[:10000]:
            if (
                not isinstance(pos, int)
                or isinstance(pos, bool)
                or not 0 <= pos < 10000
                or pos in words
            ):
                return None
            words[pos] = word
    if not words or set(words) != set(range(len(words))):
        return None
    parts = []
    remaining = 16000
    for i in range(len(words)):
        parts.append(words[i][:remaining])
        remaining -= len(parts[-1]) + 1
        if remaining <= 0:
            break
    return sanitize_excerpt(" ".join(parts))


def parse_excerpts(
    provider: str,
    raw_bytes: bytes,
    *,
    query: str,
    lane: str,
    depth: int,
    include_extras: bool = True,
    retain_raw: bool = False,
    provider_failed: bool = False,
) -> ExcerptReceipt:
    """Parse a bounded page, preserving field classes and explicit outcome state."""
    if depth < 1 or depth > 1000:
        raise ValueError("invalid requested depth")
    digest = hashlib.sha256(raw_bytes).hexdigest()

    def receipt(
        status: ExcerptStatus, records: tuple[DiscoveryExcerpt, ...] = ()
    ) -> ExcerptReceipt:
        return ExcerptReceipt(
            provider=provider,
            query=query,
            lane=lane,
            depth=depth,
            sha256=digest,
            status=status,
            records=records,
            raw_base64=base64.b64encode(raw_bytes).decode("ascii") if retain_raw else None,
        )

    if len(raw_bytes) > 10_000_000:
        retain_raw = False
    if provider_failed:
        return receipt("failure")
    if len(raw_bytes) > 10_000_000:
        return receipt("malformed")
    try:
        body = json.loads(raw_bytes)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return receipt("malformed")
    if not isinstance(body, dict):
        return receipt("malformed")
    if provider == "brave":
        web = body.get("web")
        items = (
            web.get("results")
            if isinstance(web, dict)
            else ([] if body.get("type") == "search" else None)
        )
    elif provider in {"serper", "serper_scholar"}:
        items = body.get("organic", [] if isinstance(body.get("searchParameters"), dict) else None)
    elif provider == "serpsearch":
        items = body.get("organic_results")
    elif provider in {"exa", "openalex"}:
        items = body.get("results")
    elif provider == "pubmed":
        result = body.get("result")
        ids = result.get("uids") if isinstance(result, dict) else None
        items = (
            [result.get(uid) if isinstance(uid, str) else None for uid in ids[:depth]]
            if isinstance(ids, list) and isinstance(result, dict)
            else None
        )
    else:
        raise ValueError("unsupported provider")
    if not isinstance(items, list):
        return receipt("malformed")
    records: list[DiscoveryExcerpt] = []
    identities: set[str] = set()
    for item in items[:depth]:
        if not isinstance(item, dict):
            continue
        identity = item.get("url") or item.get("link") or item.get("id") or item.get("uid")
        if (
            not isinstance(identity, str)
            or not identity
            or len(identity.encode("utf-8", "replace")) > 4096
            or any(0xD800 <= ord(c) <= 0xDFFF for c in identity)
        ):
            continue
        if identity in identities:
            continue
        identities.add(identity)
        description = sanitize_excerpt(
            item.get("snippet")
            if provider in {"serper", "serper_scholar"}
            else item.get("description")
        )
        abstract = (
            _abstract(item.get("abstract_inverted_index"))
            if provider == "openalex"
            else sanitize_excerpt(item.get("abstract"))
        )
        raw_extras = (
            item.get("highlights")
            if provider == "exa"
            else item.get("extra_snippets")
            if provider == "brave"
            else None
        )
        seen = {x.casefold() for x in (description, abstract) if x}
        extras: list[str] = []
        if include_extras and isinstance(raw_extras, list):
            for raw in raw_extras[:100]:
                value = sanitize_excerpt(raw, 500 if provider == "exa" else 2000)
                if value and value.casefold() not in seen:
                    extras.append(value)
                    seen.add(value.casefold())
                    if len(extras) == 5:
                        break
        if provider == "exa" and extras:
            extras = [sanitize_excerpt(" ".join(extras), 500) or ""]
        records.append(
            DiscoveryExcerpt(
                identity=identity,
                description=description,
                abstract=abstract,
                extras=tuple(extras),
            )
        )
    return receipt("ok" if records else "malformed" if items else "empty", tuple(records))
