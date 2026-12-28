"""Read signed offline comparison inputs from a private directory."""

import base64
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from evaluations.v3_comparison_v1 import SourcePosition, Vote
from evaluations.v3_comparison_v2 import Arm, Custody, Meter, private_comparison
from evaluations.v3_diagnostics_v1 import JsonObject
from evaluations.v3_protocol import Case, Finding, Slot, Source
from evaluations.v3_quality_axes_v1 import (
    AxisVote,
    FindingAxes,
    QualityRecord,
    WorkAxes,
)
from evaluations.v3_scoring_v2 import Display, ReviewText


def slot(d: JsonObject) -> Slot:
    return Slot(d["split"], d["family"], d["kind"], tuple(d["directions"]))


def axis(d: JsonObject) -> AxisVote:
    return AxisVote(
        d["axis"],
        tuple(Vote(**v) for v in d["votes"]),
        Vote(**d["adjudication"]) if d.get("adjudication") else None,
    )


def quality(d: JsonObject) -> QualityRecord:
    return QualityRecord(
        tuple(
            FindingAxes(x["source_index"], x["finding_index"], tuple(map(axis, x["axes"])))
            for x in d["findings"]
        ),
        tuple(
            WorkAxes(
                x["direction"],
                x["position"],
                x["work"],
                axis(x["quality"]),
                axis(x["qualification"]) if x.get("qualification") else None,
            )
            for x in d["works"]
        ),
        tuple(map(axis, d["claim"])),
    )


def display(d: JsonObject) -> Display:
    sources = (
        None
        if d["sources"] is None
        else tuple(
            Source(x["rank"], tuple(Finding(**f) for f in x["findings"])) for x in d["sources"]
        )
    )
    works = (
        None
        if d["works"] is None
        else tuple((lane, tuple(SourcePosition(**w) for w in rows)) for lane, rows in d["works"])
    )
    return Display(slot(d["slot"]), sources, works, d["status"])


def arm(d: JsonObject) -> Arm:
    meters = []
    for row in d["meters"]:
        row = dict(row)
        row["limitations"] = tuple(row["limitations"])
        for field in ("provider_calls", "service_calls"):
            if row[field] is not None:
                row[field] = tuple(tuple(x) for x in row[field])
        meters.append(Meter(**row))
    row = dict(d)
    row.update(
        displays=tuple(map(display, d["displays"])),
        meters=tuple(meters),
        quality_records=tuple(map(quality, d["quality_records"])),
        review_texts=tuple(tuple(ReviewText(**t) for t in ts) for ts in d["review_texts"]),
    )
    return Arm(**row)


def run_private(
    directory: Path,
    *,
    trusted_panel_sha256: str,
    trusted_arms_sha256: str,
    public_key: Path,
) -> JsonObject:
    """The key and hashes must come from independent immutable custody."""

    def verify(payload: bytes, signature: bytes) -> bool:
        with TemporaryDirectory(prefix="ra-signature-") as tmp:
            sig = Path(tmp) / "signature"
            sig.write_bytes(signature)
            result = subprocess.run(
                [
                    "openssl",
                    "dgst",
                    "-sha256",
                    "-verify",
                    str(public_key),
                    "-signature",
                    str(sig),
                ],
                input=payload,
                capture_output=True,
                check=False,
            )
            return result.returncode == 0

    raw = json.loads((directory / "panel.json").read_bytes())
    cases = tuple(
        Case(slot(c["slot"]), c["claim"], base64.b64decode(c["review"], validate=True)) for c in raw
    )
    custody = Custody(
        trusted_panel_sha256,
        (directory / "panel.sig").read_bytes(),
        trusted_arms_sha256,
        (directory / "arms.sig").read_bytes(),
    )

    def load() -> tuple[Arm, Arm]:
        rows = json.loads((directory / "arms.json").read_bytes())
        if len(rows) != 2:
            raise ValueError("exactly two arms required")
        return arm(rows[0]), arm(rows[1])

    return private_comparison(cases, custody, verify=verify, load_arms=load)
