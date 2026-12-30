"""Look up versions and errors in the published test results. Mirrors site/src/lib/match.ts."""

from __future__ import annotations

import json
import os
import re
import ssl
import urllib.request
from collections.abc import Callable
from functools import cache
from pathlib import Path

import truststore
from packaging.version import InvalidVersion, Version

BRAND = json.loads((Path(__file__).parent / "brand.json").read_text())
SITE = BRAND["origin"] + BRAND["base"]
NICKNAMES = {
    "pytorch": "torch", "sklearn": "scikit-learn", "chroma": "chromadb", "faiss": "faiss-cpu",
    "hugging-face-hub": "huggingface-hub",
}  # fmt: skip
ORDER = ["breaks", "conflict", "fixable", "unknown", "works"]
LINE = re.compile(r"""^\s*["']?([A-Za-z][\w.-]*)(?:\[[^\]]*\])?\s*===?\s*v?(\d[\w.+]*)""", re.M)
LOCKED = re.compile(r'^name = "([\w.-]+)"\r?\nversion = "([^"]+)"', re.M)

Fetch = Callable[[str], dict]


@cache
def fetch(path: str) -> dict:
    """One file of the public API. Only the file name is sent, never the versions being checked."""
    source = os.environ.get(f"{BRAND['command'].upper()}_API", f"{SITE}/api/v1")
    request = urllib.request.Request(f"{source}/{path}", headers={"User-Agent": BRAND["command"]})
    # Certificates come from the operating system: some Pythons have none, and company networks add their own.
    certificates = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    with urllib.request.urlopen(request, timeout=30, context=certificates) as reply:
        return json.load(reply)


def normal(name: str) -> str:
    plain = re.sub(r"[-_.\s]+", "-", name.lower())
    return NICKNAMES.get(plain, plain)


def _version(text: str) -> Version:
    try:
        return Version(text.split("+")[0])
    except InvalidVersion:
        return Version("0")


def _minor(text: str) -> str:
    return ".".join(text.split("+")[0].split(".")[:2])


def read_versions(text: str, known: list[str]) -> dict[str, str]:
    """Versions from a requirements file, a lock file, `pip freeze`, `pip list` or a plain sentence."""
    found = {normal(name): version for name, version in [*LOCKED.findall(text), *LINE.findall(text)]}
    for name in [*known, *NICKNAMES]:
        spelled = "[-_.\\s]?".join(map(re.escape, name.split("-")))
        near = re.search(
            rf"(?<![\w.-]){spelled}(?:\[[^\]]*\])?(?:\s*={{1,3}}\s*|\s*[@:]\s*|\s+(?:version\s+)?)v?(\d+(?:\.\w+)*)",
            text, re.I,
        )  # fmt: skip
        if near and normal(name) not in found:
            found[normal(name)] = near[1]
    return found


def closest(version: str, tested: list[str]) -> str | None:
    """The tested version that answers for this one: the same, or one from the same minor release."""
    for match in (lambda t: _version(t) == _version(version), lambda t: _minor(t) == _minor(version)):
        if hit := next(filter(match, tested), None):
            return hit
    if version.isdigit():
        return max((t for t in tested if t.split(".")[0] == version), key=_version, default=None)
    return None


def _satisfies(version: str, sign: str, limit: str) -> bool:
    return _version(version) < _version(limit) if sign == "<" else _version(version) == _version(limit)


def settle(cell: dict, pins: dict[str, str]) -> dict:
    """A set that needs a pin is fine when the given versions already include that pin."""
    rules = [re.match(r"([\w.-]+?)(==|<)(.+)$", rule) for rule in cell.get("fix") or []]
    if cell["verdict"] != "fixable" or not rules or not all(rules):
        return cell
    done = all((have := pins.get(normal(rule[1]))) and _satisfies(have, rule[2], rule[3]) for rule in rules)
    return {**cell, "verdict": "works", "fix": []} if done else cell


def _bare(text: str) -> str:
    text = re.sub(r"(?:/[^\s'\"():,]+)+", " ", text.lower())
    return re.sub(r"[^a-z0-9_#]+", " ", re.sub(r"\d+(?:\.\w+)+", "#", text)).strip()


def find_errors(text: str, errors: list[dict]) -> list[dict]:
    """Known errors that appear in the text, best match first."""
    pasted = f" {_bare(text)} "
    words, found = set(pasted.split()), []
    for error in errors:
        said = error["message"].partition(": ")[2]  # what it says, without the type of the error in front
        full, line = _bare(error["message"]), _bare(said)
        wanted, enough = set(line.split()), len(set(line.split())) >= 4
        exact = bool(line) and (f" {full} " in pasted or (enough and f" {line} " in pasted))
        # Names in quotes tell similar errors apart, so a close match must have all of them.
        names = set(_bare(" ".join(re.findall(r"['\"`]([^'\"`]+)['\"`]", said))).split())
        share = len(wanted & words) / len(wanted) if enough and names <= words else 0
        score = 1 + len(line) / 1000 if exact else share
        if score >= 0.8:
            found.append((score, {**error, "exact": exact, "url": f"{SITE}/errors/{error['slug']}/"}))
    return [error for _, error in sorted(found, key=lambda item: -item[0])[:3]]


def check(text: str, get: Fetch = fetch) -> dict:
    """What we know about the versions in this text."""
    index = get("index.json")
    pins = read_versions(text, list(index["libraries"]))
    results, missing = [], []
    for pair in index["pairs"]:
        a, b = pair["a"], pair["b"]
        if a not in pins or b not in pins:
            continue
        asked = {a: pins[a], b: pins[b]}
        va, vb = closest(pins[a], index["libraries"][a]), closest(pins[b], index["libraries"][b])
        cell = get(f"pairs/{a}--{b}.json")["cells"].get(f"{va}|{vb}") if va and vb else None
        if cell is None:
            missing.append(asked)
            continue
        kept = {
            key: cell[key]
            for key in ("verdict", "fix", "near", "causes", "step", "reason", "error", "tested")
            if cell.get(key)
        }
        results.append({**settle(kept, pins), "asked": asked, "tested_versions": {a: va, b: vb},
                        "url": f"{SITE}/pairs/{a}-{b}/#{va}+{vb}"})  # fmt: skip
    results.sort(key=lambda result: ORDER.index(result["verdict"]))
    return {"versions": pins, "results": results, "not_tested": missing, "updated": index.get("updated", "")}


def remedy(fix: list[str]) -> str:
    """What to do in words: "pin a<2", or "add six" for a package that was missing."""
    pins = [line for line in fix if "<" in line or "=" in line]
    added = [line for line in fix if line not in pins]
    parts = [f"{verb} {' and '.join(lines)}" for verb, lines in (("add", added), ("pin", pins)) if lines]
    return " and ".join(parts) or "change one of the two versions"


def explain(text: str, get: Fetch = fetch) -> dict:
    """Known causes and fixes for the error in this text, plus a check of any versions in it."""
    return {"errors": find_errors(text, get("errors.json")["errors"]), **check(text, get)}


def write_out(report: dict) -> str:
    """The report as plain text for a terminal."""
    lines = []
    for error in report.get("errors", []):
        lines.append(f"{'Known error' if error['exact'] else 'Looks like'}: {error['message']}")
        if error.get("started_with"):
            lines.append(f"    In our tests it started with {' or '.join(error['started_with'])}")
        lines.append(f"    Fix: {remedy(error['fix'])}")
        lines.append(f"    {error['url']}")
    fine = [r for r in report["results"] if r["verdict"] == "works"]
    for result in report["results"]:
        if result["verdict"] == "works" and len(fine) > 3:
            continue
        name = " with ".join(f"{name} {version}" for name, version in result["asked"].items())
        fix = " and ".join(result.get("fix") or [])
        says = {
            "works": f"ok      {name}",
            "fixable": f"PIN     {name}: add {fix}" if fix else f"PIN     {name}: needs older packages around it",
            "breaks": f"BREAKS  {name}: fails when you {result.get('step', 'run it')}",
            "conflict": f"REFUSED {name}: the installer will not accept this set",
            "unknown": f"?       {name}: no clear answer",
        }
        lines.append(says[result["verdict"]])
        asked, near = result["asked"], result.get("near") or {}
        tested = result.get("tested_versions", asked)
        if tested != asked:
            lines.append(f"        based on our test of {' with '.join(f'{n} {v}' for n, v in tested.items())}")
        for cause in result.get("causes") or []:
            if result["verdict"] == "breaks" and cause.get("started"):
                lines.append(f"        started with {cause['package']} {cause['first_bad']}")
        if result["verdict"] in ("unknown", "conflict") and result.get("reason"):
            lines.append(f"        {result['reason']}")
        for name, version in near.items():
            kept = " ".join(f"{other} {v}" for other, v in asked.items() if other != name)
            lines.append(f"        works: {name} {version} with {kept}")
        if result["verdict"] != "works":
            lines.append(f"        {result['url']}")
    if len(fine) > 3:
        lines.append(f"ok      {len(fine)} other pairs work together")
    for asked in report["not_tested"]:
        lines.append(f"?       {' with '.join(f'{n} {v}' for n, v in asked.items())}: not tested yet")
    if not lines:
        names = ", ".join(report["versions"]) or "none"
        lines.append(f"No tested pair in this list. Versions we could read: {names}.")
    return "\n".join(lines)
