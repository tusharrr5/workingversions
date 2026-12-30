"""Which Python versions and systems each release has ready-made files for, read from the file lists on PyPI."""

from __future__ import annotations

from pathlib import Path

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.tags import compatible_tags, cpython_tags, mac_platforms
from packaging.utils import InvalidWheelFilename, parse_wheel_filename
from packaging.version import InvalidVersion, Version

from .releases import Releases
from .results import save

MINORS = range(8, 16)  # Python 3.8 to 3.15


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
