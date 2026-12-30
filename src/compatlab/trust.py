"""Check what the test jobs send before any of it is published.

Those jobs run packages from strangers. A malicious one could write a result of its own, so each result is read like
a form filled in by a stranger: known fields, packages from the tested set and exact versions. People copy our install
commands, so nothing may get through that would make an installer fetch something else.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

from .agent import FORGOTTEN
from .lab import Lock
from .results import KNOWN, name_of

VERSION = r"[0-9][0-9A-Za-z.!+]{0,60}"
EXACT = re.compile(rf"([a-z0-9]+(?:-[a-z0-9]+)*)==({VERSION})")
PIN = re.compile(rf"([a-z0-9]+(?:-[a-z0-9]+)*)(?:==|<)({VERSION})")
DAY = re.compile(r"20\d\d-\d\d-\d\d")
LONGEST = {"type": 200, "message": 3000, "final": 3000, "traceback": 6000}


def read(catalog: dict, folder: Path) -> list[dict]:
    """Every result we can believe. The others are left out and named in the log."""
    found = []
    for file in sorted(folder.rglob("*.jsonl")):
        for number, line in enumerate(file.read_text(errors="replace").splitlines(), 1):
            try:
                found.append(check(catalog, json.loads(line)))
            except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as problem:
                why = plain(f"{type(problem).__name__}: {problem}", 200).replace("\n", " ")
                print(f"::warning::Left out {file.name} line {number}: {why}")
    return found


def check(catalog: dict, result: dict) -> dict:
    """The same result with nothing in it that we did not ask for. Raises an error if it cannot be ours."""
    demand(result["raw"] in (*KNOWN, "unknown", "same"), "unknown verdict")
    tomorrow = (datetime.now(UTC) + timedelta(days=1)).strftime("%Y-%m-%d")
    demand(DAY.fullmatch(result["tested"]) and result["tested"] <= tomorrow, "wrong date")
    clean = {"raw": result["raw"], "tested": result["tested"]}
    pins = {}
    if "recipe" in result:
        demand(catalog["recipes"][result["recipe"]], "unknown recipe")
        clean["recipe"] = result["recipe"]
    else:
        pair = {name_of(pair): pair for pair in catalog["pairs"]}[result["pair"]]
        pins = {pair["a"]: result["a"], pair["b"]: result["b"]}
        demand(all(re.fullmatch(VERSION, version) for version in pins.values()), "wrong version")
        clean |= {"pair": result["pair"], "a": result["a"], "b": result["b"]}

    sets = {"lock": {}, "fixed_lock": {}}
    for kind in sets:
        if lines := result.get(kind):
            demand(
                len(lines) < 600 and all(EXACT.fullmatch(line) for line in lines), f"{kind} is not a list of versions"
            )
            sets[kind] = Lock.parse("\n".join(lines)).versions()
            same = (Version(sets[kind][canonicalize_name(name)]) == Version(pins[name]) for name in pins)
            demand(all(same), f"{kind} is for other versions")
            clean[kind] = lines
    before, after = sets.values()
    demand(before or result["raw"] in ("conflict", "unknown"), "no list of versions")

    if fix := result.get("fix"):
        for line in fix:
            pin = PIN.fullmatch(line)
            demand(line in FORGOTTEN.values() or (pin and pin[1] in before), "a fix with an unknown package")
            wanted = Requirement(line)
            demand(wanted.specifier.contains(after[wanted.name], prereleases=True), "a fix that did not pass")
        clean["fix"] = fix
    demand(after or result["raw"] != "fixable", "a fix without the set that passed")

    if causes := result.get("causes"):
        clean["causes"] = []
        for cause in causes:
            demand(cause["package"] in before or cause["package"] in after, "a cause with an unknown package")
            demand(re.fullmatch(VERSION, cause["last_good"]) and re.fullmatch(VERSION, cause["first_bad"]), "cause")
            demand(cause["released"] == "" or DAY.fullmatch(cause["released"]), "wrong release date")
            known = {key: cause[key] for key in ("package", "last_good", "first_bad", "released")}
            clean["causes"].append(known | ({"error": plain(cause["error"], 220)} if "error" in cause else {}))

    if error := result.get("error"):
        clean["error"] = {key: plain(error[key], size, end=key == "traceback") for key, size in LONGEST.items()}
        names = [name for name in error["packages"] if re.fullmatch(r"[\w.-]{1,80}", name)]
        clean["error"]["packages"] = names[:20]
    demand(result.get("error") or result["raw"] not in ("fixable", "breaks"), "a failure without an error")

    for key, size in (("reason", 1000), ("step", 200)):
        if result.get(key):
            clean[key] = plain(result[key], size)
    if trace := result.get("trace"):
        clean["trace"] = []
        for step in trace[:150]:
            pinned = [line for line in step.get("pins", []) if PIN.fullmatch(line) or line in FORGOTTEN.values()]
            told = {key: plain(step[key], 400) for key in ("action", "result")}
            clean["trace"].append(told | ({"pins": pinned} if pinned else {}))
    if ranks := result.get("ranks"):
        clean["ranks"] = {who: [int(place) for place in ranks[who]][:20] for who in ("rules", "model") if who in ranks}
    return clean


def demand(fact, otherwise: str) -> None:
    if not fact:
        raise ValueError(otherwise)


def plain(text: str, size: int, *, end: bool = False) -> str:
    """Readable characters only, and no more than we want to store."""
    text = text[-size:] if end else text[:size]
    return "".join(letter for letter in text if letter.isprintable() or letter in "\n\t")
