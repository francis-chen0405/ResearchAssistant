"""Conservative local checks for captures that contain no usable source content."""

import re
from bisect import bisect_left
from urllib.parse import urlsplit

from researchassistant.contracts.v3_capture import CaptureMap

_BROWSER = re.compile(
    r"\b(?:checking (?:your )?browser|verify (?:that )?you(?:'re| are) (?:a )?human|"
    r"performing security verification|enable javascript and cookies|"
    r"javascript (?:is required|must be enabled)|(?:complete|solve|enter) (?:the |a )?captcha|"
    r"captcha (?:verification|challenge|required|code)|cloudflare ray id|"
    r"checking if the site connection is secure|browser verification)\b|"
    r"\bjust a moment(?=\.{2,}|…)",
    re.I,
)
_CAPTCHA_LABEL = re.compile(r"^\s*captcha[.!:]?\s*$", re.I | re.M)
_LOGIN = re.compile(
    r"\b(?:sign in to (?:continue|access|view|read)|log in to (?:continue|access|view|read)|"
    r"login required|authentication required|access denied|you (?:do not|don't) have permission|"
    r"(?:please )?(?:sign in|log in) to (?:your account|continue|access|view|read)|"
    r"subscribe to (?:continue|read|access)|sign in with (?:your|google|institution)|"
    r"forgot (?:your )?password|create (?:an? )?account|enter your (?:email|password)|"
    r"(?:must|need to) be (?:logged|signed) in|please (?:sign|log) in[.!]?$)\b",
    re.I,
)
_NAV = re.compile(
    r"^(?:skip to (?:main )?content|home|menu|navigation|search|sign in|log in|login|"
    r"register|subscribe|privacy|privacy policy|cookie (?:policy|settings)|"
    r"terms (?:of (?:use|service)|and conditions)|"
    r"all rights reserved|copyright(?:\s.*)?|disclosures?|conflicts? of interest|"
    r"competing interests|back to (?:top|search results)|share|advertisement|"
    r"accept (?:all )?cookies|manage (?:cookie )?preferences)[\s.!:©]*$",
    re.I,
)
_PRIVACY_BADGE = re.compile(r"^powered and protected by(?:\s+(?:privacy|recaptcha))?$", re.I)
_DISCLOSURE = re.compile(
    r"^(?:(?:disclosures?|conflicts? of interest|competing interests|funding|acknowledg(?:e)?ments)"
    r"\s*(?:[:–—-]|\b(?:the authors?|none|no |this (?:work|study)|supported|declares?))|"
    r"(?:the )?authors? (?:declare|report|have|disclose|state|confirm)|"
    r"(?:©|copyright\b)|no (?:competing interests|conflicts? of interest)|"
    r"publisher(?:'s|’s)? note\b|all rights reserved\b|"
    r"this (?:article|work) is licensed under\b)",
    re.I,
)
_INTERSTITIAL = re.compile(
    r"\b(?:your browser will redirect|please (?:wait|enable javascript)|"
    r"this process is automatic|checking your connection|verify your identity|"
    r"security service to protect|enable cookies to continue|"
    r"site owner may have set restrictions|complete (?:the |a )?security check|"
    r"protected by (?:cloudflare|recaptcha)|ray id)\b",
    re.I,
)
_FACT = re.compile(
    r"\b(?:reduced|increased|decreased|improved|declined|fell|rose|predicted|"
    r"associated|observed|found|caused|correlated|exceeded|outperformed)\b",
    re.I,
)
_COOKIE = re.compile(
    r"^(?:we (?:use|and our partners use) cookies|this (?:site|website) uses cookies|"
    r"by (?:continuing|using this (?:site|website)))\b",
    re.I,
)
_NAV_LIST = re.compile(
    r"^(?:(?:home|about|contact|menu|search|sign in|log in|register|privacy|terms|"
    r"articles|topics|resources|help|next|previous)[\s|·›»/,:;–—-]*){2,}$",
    re.I,
)


def redirect_reason(original: str, resolved: str) -> str | None:
    """Recognize redirects to explicit access screens."""
    if original == resolved:
        return None
    segments = set(urlsplit(resolved).path.casefold().strip("/").split("/"))
    if segments & {"captcha", "challenge", "cdn-cgi"}:
        return "unusable_browser_check"
    if segments & {"login", "log-in", "signin", "sign-in", "auth"}:
        return "unusable_login"
    return None


def unusable_reason(text: str, mapping: CaptureMap) -> str | None:
    """Return a stable reason only when visible content has no substantive body."""
    blocks = mapping.blocks
    lines = [(text[b.start : b.end].strip(), b) for b in blocks]
    whole = "\n".join(s for s, _ in lines)
    links = sorted(mapping.links, key=lambda link: link.start)
    link_starts = [link.start for link in links]
    browser = bool(
        _BROWSER.search(whole) or _CAPTCHA_LABEL.search(whole) or _INTERSTITIAL.search(whole)
    )
    login = bool(_LOGIN.search(whole))
    substantive = False
    for line, block in lines:
        if not line or block.kind in {"heading", "author", "date"}:
            continue
        if (
            _NAV.fullmatch(line)
            or _PRIVACY_BADGE.fullmatch(line)
            or _NAV_LIST.fullmatch(line)
            or _DISCLOSURE.search(line)
            or _COOKIE.search(line)
        ):
            continue
        if (
            _BROWSER.search(line)
            or _CAPTCHA_LABEL.fullmatch(line)
            or _LOGIN.search(line)
            or _INTERSTITIAL.search(line)
        ):
            continue
        # A block composed entirely of links is navigation, even with long labels.
        covered = 0
        for index in range(bisect_left(link_starts, block.start), len(links)):
            link = links[index]
            if link.start >= block.end:
                break
            covered += max(0, min(block.end, link.end) - max(block.start, link.start))
        if covered >= max(1, len(line) * 0.75):
            continue
        words = re.findall(r"\b[\w]+\b", line)
        # Short factual statements and table cells can carry evidence. Bare labels cannot.
        if (
            len(words) >= 4
            or (len(words) >= 2 and _FACT.search(line))
            or (len(words) >= 2 and mapping.parser == "plain/ncbi-pubmed-xml-v1")
            or (block.kind == "cell" and len(words) >= 2)
        ):
            substantive = True
            break
    if substantive:
        return None
    if browser:
        return "unusable_browser_check"
    if login:
        return "unusable_login"
    if any(
        _NAV.fullmatch(s)
        or _PRIVACY_BADGE.fullmatch(s)
        or _NAV_LIST.fullmatch(s)
        or _DISCLOSURE.search(s)
        or _COOKIE.search(s)
        for s, _ in lines
    ):
        return "unusable_navigation"
    if mapping.links or any(b.kind in {"heading", "author", "date"} for _, b in lines):
        return "unusable_navigation"
    return "unusable_empty"
