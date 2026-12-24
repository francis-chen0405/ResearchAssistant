"""Local fixtures for mocked desktop builds."""

import os
import shutil
from pathlib import Path


def stage_pinned_license(source_desktop: Path, desktop: Path) -> None:
    source = source_desktop / "licenses/tokenizers-0.21.0-LICENSE.txt"
    target = desktop / "licenses" / source.name
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)


def simulate_frozen_licenses(command: list[str], desktop: Path) -> None:
    """Copy the license entries as PyInstaller's onedir build would."""
    internal = desktop / "build/python/researchassistant-backend/_internal"
    for index, argument in enumerate(command):
        if argument != "--add-data":
            continue
        source, destination = command[index + 1].rsplit(os.pathsep, 1)
        if Path(destination).parts[:1] != ("licenses",):
            continue
        target = internal / destination / Path(source).name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
