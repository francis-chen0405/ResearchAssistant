"""Selective digital PDF capture. Only called inside the owned PDF worker."""

from __future__ import annotations

import re
from hashlib import sha256
from io import BytesIO

import pypdf

from researchassistant.contracts.v3_capture import (
    MAX_TEXT_BYTES,
    Block,
    CapturedDocument,
    CaptureMap,
    CapturePolicy,
    Omission,
)
from researchassistant.contracts.v3_common import digest
from researchassistant.providers.normalization import NormalizationError, _normalize_visible_text
from researchassistant.providers.v3_tables import add_tables

_HEADINGS = (
    r"results?|findings?|comparisons?|outcomes?|conclusions?",
    r"tables?|figures?|captions?",
    r"methods?|methodology|limitations?|caveats?",
    r"references|appendix|appendices",
)
_CACHE_BYTES = 16 * 1024 * 1024


def _rank(label: str, policy: CapturePolicy) -> int:
    lower = label.casefold()
    if re.search(r"\b(?:abstract|executive summary|summary)\b", lower):
        return 0
    if policy.clue.strip().casefold() in lower:
        return 1
    words = set(re.findall(r"\w{4,}", policy.clue.casefold()))
    if len(words.intersection(re.findall(r"\w+", lower))) >= min(2, len(words)) and words:
        return 1
    for pattern, score in zip(_HEADINGS, (2, 3, 4, 5), strict=True):
        if re.search(rf"\b(?:{pattern})\b", lower):
            return score
    return 6


def _outlines(reader: pypdf.PdfReader) -> tuple[dict[int, str], int, bool]:
    # reader.outline eagerly walks the whole tree, including arbitrary nesting.
    labels: dict[int, str] = {}
    seen: set[int] = set()
    try:
        tree = reader.root_object.get("/Outlines")
        if not tree:
            return labels, 0, False
        stack = [tree.get_object().get("/First")]
        while stack and len(seen) < 512:
            ref = stack.pop()
            if not ref:
                continue
            node = ref.get_object()
            if id(node) in seen:
                continue
            seen.add(id(node))
            stack.extend((node.get("/Next"), node.get("/First")))
            dest = node.get("/Dest")
            if not dest and "/A" in node and node["/A"].get("/S") == "/GoTo":
                dest = node["/A"].get("/D")
            if dest:
                dest = dest.get_object()
            if isinstance(dest, list) and dest:
                page = reader.get_page_number(dest[0].get_object())
                label = str(node.get("/Title", "")).strip()[:256]
                if page is not None and page >= 0 and label:
                    labels[page + 1] = label
        return labels, len(seen), bool(stack)
    except Exception:
        # A damaged bookmark is not a failure of the independent text layer.
        return labels, len(seen), True


def _sample(pool: list[int], slots: int) -> list[int]:
    if slots <= 1:
        return pool[:slots]
    # Nearest integer with exact ties going to the earlier page.
    return [pool[(2 * i * (len(pool) - 1) + slots - 2) // (2 * (slots - 1))] for i in range(slots)]


def _gaps(
    total: int, retained: dict[int, str], skipped: dict[int, str], partial: dict[int, Omission]
) -> tuple[Omission, ...]:
    result: list[Omission] = []
    page = 1
    while page <= total:
        if page in partial:
            result.append(partial[page])
        elif page not in retained:
            first = page
            reason = skipped.get(first, "page_limit")
            while (
                page < total
                and page + 1 not in retained
                and skipped.get(page + 1, "page_limit") == reason
            ):
                page += 1
            result.append(Omission(first_page=first, last_page=page, reason=reason))
        page += 1
    return tuple(result)


def extract(payload: bytes, policy: CapturePolicy) -> CapturedDocument:
    reader = pypdf.PdfReader(BytesIO(payload), strict=True)
    if reader.is_encrypted or not 1 <= int(reader.root_object["/Pages"]["/Count"]) <= 50_000:
        raise NormalizationError("unsupported_pdf", "encrypted or excessive PDF page tree")
    total = len(reader.pages)
    if not 1 <= total <= 50_000:
        raise NormalizationError("unsupported_pdf", "invalid PDF page tree")
    labels, nodes, limited = _outlines(reader)
    slots = min(total, policy.max_pages)
    cache: dict[int, str] = {}
    skipped: dict[int, str] = {}
    calls: list[int] = []
    available = _CACHE_BYTES
    clipped: dict[int, int] = {}

    def read(page: int) -> None:
        nonlocal available
        if page in calls or len(calls) >= slots:
            return
        calls.append(page)
        try:
            value = _normalize_visible_text(
                reader.pages[page - 1].extract_text() or "", remove_boilerplate=False
            )
        except Exception:
            skipped[page] = "parse_error"
            return
        if not value:
            skipped[page] = "no_text"
            return
        encoded = value.encode()
        size = len(encoded)
        if size > available:
            clipped[page] = len(value)
            prefix = encoded[:available].decode("utf-8", "ignore")
            value = prefix[: max(prefix.rfind(" "), prefix.rfind("\n"), 0)].rstrip()
            if not value:
                skipped[page] = "byte_limit"
                return
            size = len(value.encode())
        available -= size
        cache[page] = value

    # Only inspect opening pages which already have a fallback slot. A
    # one-page budget with useful bookmarks spends its only call on the winner.
    pool = list(range(1, total + 1))
    fallback = _sample(pool, slots)
    useful = sum(_rank(label, policy) < 6 for label in labels.values())
    if slots > useful:
        for page in fallback[: min(2, slots - useful, max(1, slots // 3))]:
            if page > 3:
                break
            read(page)
            opening = cache.get(page, "")[:8192]
            if re.search(r"\bcontents\b", opening, re.I):
                for line in opening.splitlines()[:128]:
                    match = re.fullmatch(r"(.{1,256}?)\s*[.\s]+(\d{1,5})", line)
                    if match and 1 <= (target := int(match[2])) <= total:
                        labels.setdefault(target, match[1].strip())
    prescan = tuple(calls)
    ranked = sorted(
        (p for p in labels if 1 <= p <= total and _rank(labels[p], policy) < 6),
        key=lambda p: (_rank(labels[p], policy), p),
    )
    if ranked:
        chosen = set(calls)
        for p in ranked:
            if len(chosen) == slots:
                break
            chosen.add(p)
        selected = sorted(
            chosen | set(_sample([p for p in pool if p not in chosen], slots - len(chosen)))
        )
    else:
        selected = fallback
    for page in (*ranked, *selected):
        if page in selected:
            read(page)
    # Spend retained words on the strongest sections first, then emit source order.
    remaining, space = policy.max_words, MAX_TEXT_BYTES
    retained: dict[int, str] = {}
    partial: dict[int, Omission] = {}
    for page in sorted(
        cache, key=lambda p: (_rank(labels.get(p, "") + "\n" + cache[p][:512], policy), p)
    ):
        value = cache[page]
        end = 0
        reason = "word_limit"
        page_space = space - (2 if retained else 0)
        for match in re.finditer(r"\S+", value):
            if not remaining:
                break
            size = len(value[end : match.end()].encode())
            if size > page_space:
                reason = "byte_limit"
                break
            remaining -= 1
            page_space -= size
            end = match.end()
        if end:
            space = page_space
            retained[page] = value[:end]
            if end < len(value) or page in clipped:
                if end == len(value):
                    reason = "byte_limit"
                partial[page] = Omission(
                    first_page=page,
                    last_page=page,
                    reason=reason,
                    start=end,
                    end=clipped.get(page, len(value)),
                )
        else:
            skipped[page] = reason
    if not retained:
        raise NormalizationError("unsupported_pdf", "no usable embedded text")
    blocks: list[Block] = []
    cursor = 0
    for page, value in sorted(retained.items()):
        first = value.split("\n", 1)[0][:256]
        section = labels.get(page) or (
            first if len(first) <= 100 and _rank(first, policy) < 6 else None
        )
        blocks.append(
            Block(start=cursor, end=cursor + len(value), page=page, section=section, kind="page")
        )
        cursor += len(value) + 2
    text = "\n\n".join(retained[p] for p in sorted(retained))
    mapping = CaptureMap(
        policy=policy,
        parser=f"pypdf/{pypdf.__version__}/select-1",
        source_sha256=sha256(payload).hexdigest(),
        text_sha256=digest(text),
        total_pages=total,
        extracted_pages=tuple(calls),
        prescan_pages=prescan,
        outline_nodes=nodes,
        sampled=total > slots and not ranked,
        blocks=tuple(blocks),
        omissions=_gaps(total, retained, skipped, partial),
        losses=("outline_incomplete",) if limited else (),
    )
    return CapturedDocument.seal(text, add_tables(payload, text, mapping))
