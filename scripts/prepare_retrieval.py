"""Download and verify pinned retrieval assets at build time."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESOURCE = ROOT / "backend/src/researchassistant/resources/retrieval"
BASE = "https://huggingface.co/Xenova/bge-small-en-v1.5/resolve"


def main() -> None:
    manifest = json.loads((RESOURCE / "manifest.json").read_text(encoding="utf-8"))
    revision = manifest["revision"]
    for name, expected in manifest["files"].items():
        destination = RESOURCE / name
        if (
            destination.exists()
            and hashlib.sha256(destination.read_bytes()).hexdigest() == expected
        ):
            continue
        remote = f"onnx/{name}" if name.endswith(".onnx") else name
        url = f"{BASE}/{revision}/{remote}?download=true"
        fd, temporary = tempfile.mkstemp(dir=RESOURCE, prefix=".download-")
        try:
            digest = hashlib.sha256()
            with (
                os.fdopen(fd, "wb") as output,
                urllib.request.urlopen(url, timeout=120) as response,
            ):
                while chunk := response.read(1024 * 1024):
                    digest.update(chunk)
                    output.write(chunk)
            if digest.hexdigest() != expected:
                raise ValueError(f"SHA-256 mismatch for {name}")
            os.replace(temporary, destination)
        finally:
            Path(temporary).unlink(missing_ok=True)
        print(f"Verified {name}")


if __name__ == "__main__":
    main()
