"""What each release of a library asks for from the library that we test it with."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

from .releases import PYTHON, Releases, fetch
from .results import load, name_of, save

# Packages that two libraries often want in different versions. Then the two cannot be installed together.
THROUGH = ["huggingface-hub", "langchain-core", "langsmith", "numpy", "pydantic"]
SIGNS = ["==", ">=", ">", "!=", "<=", "<"]  # the lower limit first, as people write it
# The machine that we test on. An extra is something that people have to ask for.
MACHINE = {
    "python_version": PYTHON, "python_full_version": f"{PYTHON}.0", "implementation_name": "cpython",
    "platform_python_implementation": "CPython", "sys_platform": "linux", "platform_system": "Linux",
    "platform_machine": "x86_64", "os_name": "posix", "extra": "",
}  # fmt: skip


def rule(library: str, lines: list[str]) -> str | None:
    """What these requirements say about one library: "" for nothing, None if we cannot compare it with a version."""
    limits = set()
    for line in lines:
        if canonicalize_name(re.match(r"\s*([A-Za-z0-9_.-]*)", line)[1]) != library:
            continue
        try:
            wanted = Requirement(line)
        except InvalidRequirement:
            return None
        if wanted.marker and not wanted.marker.evaluate(MACHINE):
            continue
        for part in wanted.specifier:
            sign, limit = part.operator, part.version
            if sign == "~=" or (sign == "==" and limit.endswith(".*")):  # a range in short
                numbers = limit.removesuffix(".*").split(".")
                kept = numbers[:-1] if sign == "~=" else numbers
                if not all(number.isdecimal() for number in numbers):
                    return None
                limits |= {(">=", ".".join(numbers)), ("<", ".".join([*kept[:-1], str(int(kept[-1]) + 1)]))}
            elif sign in SIGNS and re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", limit):
                limits.add((sign, limit))
            else:
                return None
    ordered = sorted(limits, key=lambda one: (SIGNS.index(one[0]), Version(one[1])))
    return ",".join(sign + limit for sign, limit in ordered)


def _ordered(rules: dict[str, str]) -> dict[str, str]:
    return {version: rules[version] for version in sorted(rules, key=Version)}


def _read(name: str, version: str) -> list[str] | None:
    try:
        return json.loads(fetch(f"https://pypi.org/pypi/{name}/{version}/json"))["info"]["requires_dist"] or []
    except (OSError, ValueError, KeyError):
        return None  # tried again the next time


def refresh(catalog: dict, data: Path, releases: Releases, read: Callable[[str, str], list[str] | None] = _read) -> int:
    """Write down what every new release asks for, and return how many releases were new."""
    files = {name_of(pair): load(data / "needs" / f"{name_of(pair)}.json", {}) for pair in catalog["pairs"]}
    new = {
        (library, release.version)
        for pair in catalog["pairs"]
        for library in (pair["a"], pair["b"])
        for release in releases.of(library)
        if release.version not in files[name_of(pair)].get(library, {})
    }
    with ThreadPoolExecutor(16) as pool:
        lines = dict(zip(new, pool.map(lambda one: read(*one), new), strict=True))
    for pair in catalog["pairs"]:
        known, rules = files[name_of(pair)], {}
        through = {third: {} for third in THROUGH if third not in (pair["a"], pair["b"])}
        for library, other in ((pair["a"], pair["b"]), (pair["b"], pair["a"])):
            mine = dict(known.get(library, {}))
            shared = {third: dict(known.get("through", {}).get(third, {}).get(library, {})) for third in through}
            for version in (version for name, version in new if name == library and version not in mine):
                asks = lines[library, version]
                if asks is None or (found := rule(other, asks)) is None:
                    continue
                mine[version] = found
                for third in through:
                    if wanted := rule(third, asks):
                        shared[third][version] = wanted
            rules[library] = _ordered(mine)
            for third in through:
                through[third][library] = _ordered(shared[third])
        if through := {third: found for third, found in through.items() if all(found.values())}:
            rules["through"] = through
        save(data / "needs" / f"{name_of(pair)}.json", rules)
    return len(new)


def ask_all(catalog: dict, data: Path, read: Callable[[str, str], list[str] | None] = _read) -> int:
    """Write down all that every tested release asks for: it tells which releases of any two libraries cannot meet."""
    known = load(data / "asks.json", {})
    listed = load(data / "versions.json", {"libraries": {}})["libraries"]  # those that the next nights test
    tested = {
        name: {one["version"] for one in listed.get(name, {}).get("versions", [])} for name in catalog["libraries"]
    }
    for pair in catalog["pairs"]:
        for cell in load(data / "pairs" / f"{name_of(pair)}.json", {"cells": {}})["cells"]:
            for library, version in zip((pair["a"], pair["b"]), cell.split("|"), strict=True):
                tested[library].add(version)
    new = [(name, version) for name in tested for version in sorted(tested[name] - {*known.get(name, {})})]
    with ThreadPoolExecutor(16) as pool:
        lines = dict(zip(new, pool.map(lambda one: read(*one), new), strict=True))
    for (library, version), asks in lines.items():
        if asks is None:
            continue
        others = sorted({canonicalize_name(re.match(r"\s*([A-Za-z0-9_.-]*)", line)[1]) for line in asks} - {library})
        rules = {other: rule(other, asks) for other in others}
        known.setdefault(library, {})[version] = {other: wanted for other, wanted in rules.items() if wanted}
    save(data / "asks.json", {name: _ordered(known[name]) for name in tested if known.get(name)})
    return len(new)
