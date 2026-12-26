"""Build local-platform desktop resources with bundled Python, Node and Chromium."""

from __future__ import annotations

import hashlib
import importlib.metadata
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from researchassistant.runtime.application_runtime import python_tls_policy_path

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"
RESOURCES = DESKTOP / "build/resources"
NODE_VERSION = "24.18.0"
# https://github.com/huggingface/tokenizers/blob/v0.21.0/LICENSE
TOKENIZERS_LICENSE_SHA256 = "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4"


def run(args: list[str], *, cwd: Path = ROOT, env: dict[str, str] | None = None) -> None:
    subprocess.run(args, cwd=cwd, env=env, check=True)


def replace_tree(source: Path, destination: Path) -> None:
    """Replace generated resources from a complete fresh source tree."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=f".{destination.name}.", dir=destination.parent
    ) as temp_dir:
        staged = Path(temp_dir) / destination.name
        shutil.copytree(source, staged)
        if destination.exists():
            shutil.rmtree(destination)
        staged.replace(destination)


def retrieval_license_files() -> dict[Path, Path]:
    """Return required license files and their paths within the frozen bundle."""
    numpy = importlib.metadata.distribution("numpy")
    numpy_licenses = [
        entry
        for entry in numpy.files or ()
        if ".dist-info/" in entry.as_posix() and entry.name.lower() == "license.txt"
    ]
    if len(numpy_licenses) != 1:
        raise RuntimeError("Cannot identify the NumPy distribution license")
    onnx = importlib.metadata.distribution("onnxruntime")
    if importlib.metadata.version("tokenizers") != "0.21.0":
        raise RuntimeError("Update the bundled Tokenizers license for this version")
    tokenizers_license = DESKTOP / "licenses/tokenizers-0.21.0-LICENSE.txt"
    if hashlib.sha256(tokenizers_license.read_bytes()).hexdigest() != TOKENIZERS_LICENSE_SHA256:
        raise RuntimeError("Tokenizers license differs from the pinned upstream text")
    files = {
        Path("licenses/numpy/LICENSE.txt"): Path(numpy.locate_file(numpy_licenses[0])),
        Path("licenses/onnxruntime/LICENSE"): Path(onnx.locate_file("onnxruntime/LICENSE")),
        Path("licenses/onnxruntime/ThirdPartyNotices.txt"): Path(
            onnx.locate_file("onnxruntime/ThirdPartyNotices.txt")
        ),
        Path("licenses/tokenizers") / tokenizers_license.name: tokenizers_license,
    }
    if not all(source.is_file() for source in files.values()):
        raise RuntimeError("Missing retrieval dependency license or notice")
    return files


def check_frozen_licenses(root: Path, files: dict[Path, Path]) -> None:
    """Reject a frozen bundle that omits or changes a required notice."""
    for target, source in files.items():
        if not (root / target).is_file() or (root / target).read_bytes() != source.read_bytes():
            raise RuntimeError(f"Frozen retrieval license mismatch: {target}")


def stage_python_source() -> Path:
    """Stage only the explicit executable/data manifest, excluding caches and secrets."""
    source = ROOT / "backend/src"
    paths = [source / name for name in ("cli.py", "models.py", "store.py")]
    for name in ("researchassistant", "agents", "providers", "frontend"):
        paths.extend((source / name).rglob("*.py"))
    paths.extend((source / "researchassistant/prompts").glob("*.md"))
    paths.extend(
        source / "researchassistant/evidence/fonts" / name
        for name in (
            "unifont-15.0.01.ttf",
            "UNIFONT-LICENSE.txt",
            "README.md",
        )
    )
    # Fail before staging if required retrieval assets are absent or corrupt.
    from researchassistant.common.retrieval import offline_smoke

    offline_smoke()
    paths.extend(
        path
        for path in (source / "researchassistant/resources/retrieval").glob("*")
        if path.is_file()
        and path.name
        in {"model_quantized.onnx", "tokenizer.json", "manifest.json", "reference.json", "NOTICE"}
    )
    destination = DESKTOP / "build/source-data/backend"
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="python-source-", dir=destination.parent) as temporary:
        staged = Path(temporary) / "backend"
        for path in paths:
            target = staged / "src" / path.relative_to(source)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
        shutil.copyfile(ROOT / "backend/pyproject.toml", staged / "pyproject.toml")
        replace_tree(staged, destination)
    return destination


def stage_node() -> Path:
    architecture = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "x64", "AMD64": "x64"}[
        platform.machine()
    ]
    system = {"darwin": "darwin", "win32": "win"}[sys.platform]
    suffix = "zip" if sys.platform == "win32" else "tar.gz"
    stem = f"node-v{NODE_VERSION}-{system}-{architecture}"
    filename = f"{stem}.{suffix}"
    base = f"https://nodejs.org/dist/v{NODE_VERSION}/"
    archive = DESKTOP / "build" / filename
    with urllib.request.urlopen(base + "SHASUMS256.txt", timeout=60) as response:
        checksums = response.read().decode("utf-8")
    expected = next(line.split()[0] for line in checksums.splitlines() if line.endswith(filename))
    if not archive.is_file() or hashlib.sha256(archive.read_bytes()).hexdigest() != expected:
        urllib.request.urlretrieve(base + filename, archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != expected:
        raise RuntimeError("Bundled Node checksum mismatch")
    with tempfile.TemporaryDirectory(prefix="node-unpack-", dir=DESKTOP / "build") as temp_dir:
        unpack = Path(temp_dir)
        if suffix == "zip":
            with zipfile.ZipFile(archive) as zipped:
                zipped.extractall(unpack)
        else:
            with tarfile.open(archive) as tar:
                tar.extractall(unpack, filter="data")
        replace_tree(unpack / stem, RESOURCES / "node")
    return RESOURCES / "node" / ("node.exe" if sys.platform == "win32" else "bin/node")


def stage_acquisition(source: Path) -> None:
    """Apply the reviewed connection policy only to the exact locked upstream bytes."""
    upstream = source / "node_modules/wigolo/dist/cache/db.js"
    expected = "3fbee2a93d4424d2174fd758141b945d54aa198e24a030482c7101ce485385f1"
    if hashlib.sha256(upstream.read_bytes()).hexdigest() != expected:
        raise RuntimeError("Wigolo cache integration requires the reviewed 0.2.1 source")
    network_sources = {
        "router.js": "d3459edd5b8cd5790bcec48b3aae7b9ef02e09a1582ed18b57b50cc20bac85b9",
        "http-client.js": "708dc18a71974a8722cac462786c29f42f529bdaeeac7793db939eda942038ac",
        "browser-pool.js": "34dabb86d958dc7b4a493fb6b1c64e46a44c972cbb9abdc7e19684a47552dfad",
    }
    for name, digest in network_sources.items():
        path = source / "node_modules/wigolo/dist/fetch" / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise RuntimeError("Wigolo network integration requires the reviewed 0.2.1 source")
    destination = RESOURCES / "acquisition"
    replace_tree(source, destination)
    cache = destination / "node_modules/wigolo/dist/cache"
    shutil.copyfile(source / "cache-policy.mjs", cache / "ra-cache-policy.mjs")
    original = upstream.read_text(encoding="utf-8")
    patched = 'import { prepareCacheConnection } from "./ra-cache-policy.mjs";\n' + original
    patched = patched.replace("  instance = db;", "  prepareCacheConnection(db);\n  instance = db;")
    (cache / "db.js").write_text(patched, encoding="utf-8")


def main() -> None:
    # Validate retrieval assets before fetching or building other resources.
    source_data = stage_python_source()
    RESOURCES.mkdir(parents=True, exist_ok=True)
    if "--backend-only" not in sys.argv:
        node = stage_node()
        node_bin = node.parent
        env = {**os.environ, "PATH": str(node_bin) + os.pathsep + os.environ.get("PATH", "")}
        npm_cli = (node_bin if sys.platform == "win32" else node_bin.parent / "lib") / (
            "node_modules/npm/bin/npm-cli.js"
        )
        acquisition = DESKTOP / "acquisition"
        run([str(node), str(npm_cli), "ci", "--no-audit", "--no-fund"], cwd=acquisition, env=env)
        browser_env = {**env, "PLAYWRIGHT_BROWSERS_PATH": str(RESOURCES / "browsers")}
        run(
            [str(node), str(acquisition / "node_modules/playwright/cli.js"), "install", "chromium"],
            env=browser_env,
        )
        stage_acquisition(acquisition)
        run(
            [str(node), str(ROOT / "frontend/node_modules/next/dist/bin/next"), "build"],
            cwd=ROOT / "frontend",
            env={
                **env,
                "RESEARCHASSISTANT_DESKTOP": "1",
                "NEXT_PUBLIC_RESEARCH_API_URL": "",
                "NEXT_TELEMETRY_DISABLED": "1",
            },
        )
        replace_tree(ROOT / "frontend/out", RESOURCES / "frontend")
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--name",
        "researchassistant-backend",
        "--paths",
        str(ROOT / "backend/src"),
        "--distpath",
        str(DESKTOP / "build/python"),
        "--workpath",
        str(DESKTOP / "build/pyinstaller"),
        "--specpath",
        str(DESKTOP / "build"),
        "--collect-submodules",
        "agents",
        "--collect-submodules",
        "providers",
        "--collect-submodules",
        "frontend",
        # The PyInstaller onnxruntime hook collects provider libraries. Avoid
        # collecting its training, quantization and transformer tooling.
        "--hidden-import",
        "onnxruntime",
        "--hidden-import",
        "tokenizers",
        "--collect-all",
        "pdfplumber",
        "--collect-all",
        "pdfminer",
        "--collect-all",
        "pypdfium2",
        "--collect-all",
        "pypdfium2_raw",
        # pdfplumber references pandas for type checking only. Pulling it in
        # from a developer environment also bundles the optional Arrow stack.
        "--exclude-module",
        "pandas",
        "--exclude-module",
        "streamlit",
        "--exclude-module",
        "pytest",
    ]
    licenses = retrieval_license_files()
    for target, source in licenses.items():
        command.extend(["--add-data", f"{source}{os.pathsep}{target.parent}"])
    # Include distribution metadata and bundled license notices in the frozen app.
    for distribution in (
        "numpy",
        "onnxruntime",
        "tokenizers",
        "pdfplumber",
        "pdfminer.six",
        "pypdfium2",
        "Pillow",
        "cryptography",
        "cffi",
        "pycparser",
        "charset-normalizer",
    ):
        command.extend(["--copy-metadata", distribution])
    # Source data retains the current backend ownership paths for frozen identity.
    source = source_data / "src"
    for name in ("cli.py", "models.py", "store.py"):
        command.extend(["--add-data", f"{source / name}{os.pathsep}backend/src"])
    command.extend(["--add-data", f"{source_data / 'pyproject.toml'}{os.pathsep}backend"])
    for name in ("agents", "providers", "frontend", "researchassistant"):
        command.extend(["--add-data", f"{source / name}{os.pathsep}backend/src/{name}"])
    # Some interpreters require this public certificate-rejection policy when an
    # SSLContext is created. Keep its exact bytes alongside the frozen stdlib.
    policy = python_tls_policy_path()
    if policy.is_file():
        command.extend(["--add-data", f"{policy}{os.pathsep}."])
    command.append(str(DESKTOP / "backend.py"))
    run(command)
    executable = (
        DESKTOP
        / "build/python/researchassistant-backend"
        / (
            "researchassistant-backend.exe"
            if sys.platform == "win32"
            else "researchassistant-backend"
        )
    )
    check_frozen_licenses(executable.parent / "_internal", licenses)
    environment = {
        name: os.environ[name]
        for name in (
            "HOME",
            "USERPROFILE",
            "LOCALAPPDATA",
            "APPDATA",
            "SystemRoot",
            "WINDIR",
            "TEMP",
            "TMPDIR",
        )
        if name in os.environ
    }
    environment["PATH"] = ""
    with tempfile.TemporaryDirectory(prefix="frozen-tls-check-") as temporary:
        run([str(executable), "--check-tls-runtime"], cwd=Path(temporary), env=environment)
        run([str(executable), "--check-retrieval-runtime"], cwd=Path(temporary), env=environment)
    replace_tree(
        DESKTOP / "build/python/researchassistant-backend",
        RESOURCES / "backend",
    )
    print(f"Desktop resources prepared: {RESOURCES}")


if __name__ == "__main__":
    main()
