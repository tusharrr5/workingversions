"""Which Python versions and systems each release has ready-made files for, read from the file lists on PyPI."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.tags import compatible_tags, cpython_tags, mac_platforms
from packaging.utils import InvalidWheelFilename, parse_wheel_filename
from packaging.version import InvalidVersion, Version

from .releases import Releases
from .results import load, save

MINORS = range(8, 16)  # Python 3.8 to 3.15
RECENT = range(10, 16)
# The names that uv has for them. New files for Macs ask for a recent macOS, so this counts from macOS 15.
PLATFORMS = {"linux": "x86_64-manylinux_2_28", "windows": "x86_64-pc-windows-msvc", "mac": "aarch64-apple-darwin"}
MACOS = {"MACOSX_DEPLOYMENT_TARGET": "15.0"}


def _linux(chip: str, *older: str) -> list[str]:
    return [f"manylinux_2_{number}_{chip}" for number in range(5, 40)] + [
        f"{name}_{chip}" for name in (*older, "linux")
    ]


SYSTEMS = {
    "linux": _linux("x86_64", "manylinux1", "manylinux2010", "manylinux2014"),
    "linux-arm": _linux("aarch64", "manylinux2014"),
    "windows": ["win_amd64"],
    "mac": [*mac_platforms((26, 0), "arm64")],
    "mac-intel": [*mac_platforms((26, 0), "x86_64")],
}
# The names of the files that an installer accepts, as pip works them out.
ACCEPTS = {
    (system, minor): frozenset(
        [
            *cpython_tags((3, minor), [f"cp3{minor}"], platforms),
            *compatible_tags((3, minor), f"cp3{minor}", platforms),
        ]
    )
    for system, platforms in SYSTEMS.items()
    for minor in MINORS
}


def spans(minors: set[int]) -> str:
    """{8, 9, 10, 12} is "3.8-3.10 3.12"."""
    runs: list[list[int]] = []
    for minor in sorted(minors):
        if runs and minor == runs[-1][-1] + 1:
            runs[-1].append(minor)
        else:
            runs.append([minor])
    return " ".join(f"3.{run[0]}-3.{run[-1]}" if len(run) > 1 else f"3.{run[0]}" for run in runs)


def support(files: list[dict]) -> dict[str, str]:
    """The Python versions per system that these files cover. A system without a file is left out."""
    found: dict[str, set[int]] = {system: set() for system in SYSTEMS}
    for file in files:
        if file.get("packagetype") != "bdist_wheel" or file.get("yanked"):
            continue
        try:
            tags = parse_wheel_filename(file["filename"])[3]
            limit = SpecifierSet(file.get("requires_python") or "")
        except (InvalidSpecifier, InvalidWheelFilename, InvalidVersion):
            continue
        for (system, minor), accepted in ACCEPTS.items():
            # .99 stands for the newest patch release, which is what people have.
            if minor not in found[system] and not accepted.isdisjoint(tags) and limit.contains(f"3.{minor}.99"):
                found[system].add(minor)
    return {system: spans(minors) for system, minors in found.items() if minors}


def refresh(catalog: dict, data: Path, releases: Releases) -> None:
    """Write one file per library: every final release that people can still install, oldest first."""
    for name in catalog["libraries"]:
        known = {}
        for text, files in releases.files(name).items():
            try:
                version = Version(text)
            except InvalidVersion:
                continue
            if not version.is_prerelease and any(not file.get("yanked") for file in files):
                known[text] = support(files)
        ordered = {text: known[text] for text in sorted(known, key=Version)}
        save(data / "pythons" / f"{name}.json", {"releases": ordered})


def installs(name: str, version: str, minor: int, system: str) -> bool | None:
    """Whether uv finds files for this release and for all that it needs. It reads metadata and installs nothing."""
    command = ["uv", "pip", "compile", "-", "--quiet", "--no-header", "--no-annotate", "--only-binary", ":all:"]
    command += ["--python-version", f"3.{minor}", "--python-platform", PLATFORMS[system], "--no-python-downloads"]
    done = subprocess.run(
        command, input=f"{name}=={version}\n", capture_output=True, text=True, env={**os.environ, **MACOS}
    )
    # Any other failure, such as a lost connection, says nothing about the release.
    return True if done.returncode == 0 else False if "No solution found" in done.stderr else None


def newest(catalog: dict, data: Path, ask: Callable[[str, str, int, str], bool | None] = installs) -> None:
    """Write down which Python versions can install the newest release of every library."""
    known = load(data / "newest.json", {})
    latest = {name: [*load(data / "pythons" / f"{name}.json", {})["releases"]][-1] for name in catalog["libraries"]}
    todo = [(name, latest[name], minor, system) for name in latest for system in PLATFORMS for minor in RECENT]
    with ThreadPoolExecutor(8) as pool:
        told = dict(zip(todo, pool.map(lambda one: ask(*one), todo), strict=True))
    for name, version in latest.items():
        fits = {system: {minor: told[name, version, minor, system] for minor in RECENT} for system in PLATFORMS}
        if not any(None in answers.values() for answers in fits.values()):
            known[name] = {"version": version} | {
                system: spans({minor for minor, fine in answers.items() if fine}) for system, answers in fits.items()
            }
    save(data / "newest.json", {name: known[name] for name in catalog["libraries"] if name in known})
