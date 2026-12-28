"""Authored synthetic records shared by the offline smoke adapters."""

CLAIM = "The regional program increases course completion."
QUOTE = (
    "Among 240 surveyed adults in the regional program, 62 percent reported completing "
    "the assigned course within six months, compared with 48 percent of matched adults "
    "receiving the standard materials during the same observation period."
)
SOURCE_TEXT = (
    "The evaluation describes a voluntary regional education program. "
    f"{QUOTE} "
    "The authors note that assignment was not randomized and self-reported completion may "
    "not generalize beyond the participating region."
)
RECORDS = tuple(
    (f"https://example.org/regional-evaluation-{i}", f"Regional program evaluation {i}")
    for i in range(5)
)


def corpus_digest() -> str:
    import hashlib
    import json

    data = json.dumps([CLAIM, SOURCE_TEXT, RECORDS], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()
