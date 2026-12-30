"""Look up versions and errors in the published test results. Mirrors site/src/lib/match.ts."""

from __future__ import annotations

import json
import operator
import os
import re
import ssl
import urllib.request
from collections import Counter
from collections.abc import Callable
from functools import cache
from itertools import combinations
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
# Only plain letters and digits, so that Python and the website's JavaScript read the same things. [^\S\n] is a space
# within one line: with \s, a text with thousands of empty lines would take minutes.
LINE = re.compile(
    r"""^[^\S\n]*["']?([A-Za-z][A-Za-z0-9_.-]*)(?:\[[^\]]*\])?\s*===?\s*v?([0-9][A-Za-z0-9_]*(?:[.+][A-Za-z0-9_]+)*)""",
    re.M,
)
# What a package asks for, as error messages write it. It is not a version that somebody has.
ASKS = re.compile(
    r"(?:requires|depends[ \t\r\n]+on|has requirement)[ \t\r\n]+[A-Za-z0-9._-]+(?:\[[A-Za-z0-9,._-]*\])?"
    r"(?:[ \t]?[<>=!~]{1,3}[ \t]?[0-9][0-9A-Za-z.*+_-]*,?)+"
)
SIGN, NUMBER = r"(?:==|>=|<=|!=|~=|<|>)", r"[0-9][0-9A-Za-z+*]*(?:\.[0-9A-Za-z*][0-9A-Za-z+*]*)*"
RULE = f"{SIGN} ?{NUMBER}(?:, ?{SIGN} ?{NUMBER})*"
NAME = r"([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)(?:\[[A-Za-z0-9,._ -]*\])?"
# What pip and uv print when no file of a package fits the Python or the computer.
NOT_FOUND = [
    rf"(?:No matching distribution found for|that satisfies the requirement) [\"'`]?{NAME}({RULE})?",
    rf"(?<![A-Za-z0-9._-]){NAME}({RULE}) has no (?:usable )?wheels",
    rf"there is no version of {NAME}({RULE})?",
    rf"(?<![A-Za-z0-9._-]){NAME}({RULE}) depends on Python",
    rf"Package [\"']{NAME}()[\"'] requires a different Python",
]
SYSTEMS = {"linux": "Linux", "linux-arm": "Linux on ARM", "windows": "Windows",
           "mac": "Macs with an Apple chip", "mac-intel": "Macs with an Intel chip"}  # fmt: skip
COMPARE = {">=": operator.ge, "<=": operator.le, "<": operator.lt, ">": operator.gt, "!=": operator.ne}
LOCKED = re.compile(r'^name = "([A-Za-z0-9_.-]+)"\r?\nversion = "([^"]+)"', re.M)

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
    text = ASKS.sub(" ", text)
    found = {normal(name): version for name, version in [*LOCKED.findall(text), *LINE.findall(text)]}
    for name in [*known, *NICKNAMES]:
        near = re.search(
            rf"(?<![A-Za-z0-9_.-]){_spelled(name)}(?:\[[^\]]*\])?"
            r"""(?:\s*={1,3}\s*(?:["']|\{version = ")?|\s*[@:]\s*|\s+(?:version\s+)?)v?([0-9]+(?:\.[A-Za-z0-9_]+)*)""",
            text, re.I,
        )  # fmt: skip
        if near and normal(name) not in found:
            found[normal(name)] = near[1]
    return found


def _spelled(name: str) -> str:
    return "[-_.\\s]?".join(map(re.escape, name.split("-")))


def loose_names(text: str, known: list[str], pins: dict[str, str]) -> list[str]:
    """Libraries that a list names without an exact version, so nobody can say which one gets installed."""
    if "[[package]]" in text:  # a lock file: everything has an exact version
        return []
    lines = re.sub(r"(^|\s)#.*", r"\1", text)
    entry = r"""(?:^[^\S\n]*(?:-[^\S\n]*)?|["'])%s(?:\[[^\]]*\])?[^\S\n]*(?:[<>~^!=@;,"']|$)"""
    return [n for n in known if n not in pins and re.search(entry % _spelled(n), lines, re.M | re.I)]


def not_found(text: str) -> list[dict]:
    """Packages that an installer could not find, what was asked for, and the versions that pip could see."""
    flat, found = re.sub(r"[ \t\r\n]+", " ", text), {}
    for pattern in NOT_FOUND:
        for name, rule in re.findall(pattern, flat):
            found.setdefault(re.sub(r"[-_.]+", "-", name.lower()), (re.escape(name), rule))
    answers = []
    for plain, (name, rule) in found.items():
        # uv names every release that it tried, and after that what somebody asked for.
        wanted = re.search(rf"you require {name}({RULE})?(?![A-Za-z0-9._\[-])", flat)
        listed = re.search(rf"that satisfies the requirement {name}(?:{RULE})? \(from versions: ([^)]*)\)", flat)
        versions = listed and [version for version in listed[1].split(", ") if version != "none"]
        rule = ((wanted[1] or "") if wanted else rule).replace(" ", "")
        answers.append({"name": plain, "rule": rule, "listed": versions})
    return answers


def _minors(spans: str) -> set[int]:
    """The numbers in "3.8-3.10 3.12": 8, 9, 10 and 12."""
    ends = [span.split("-") for span in spans.split()]
    return {minor for end in ends for minor in range(int(end[0][2:]), int(end[-1][2:]) + 1)}


def in_words(spans: str) -> str:
    return " and ".join(span.replace("-", " to ") for span in spans.split())


def python_lines(python: dict[str, str]) -> list[str]:
    """The systems that a release has files for, with one line per range of Python versions."""
    lines = []
    for spans in dict.fromkeys(python.values()):
        systems = [SYSTEMS[system] for system in SYSTEMS if python.get(system) == spans]
        lines.append(
            f"Python {in_words(spans)}: {' and '.join([', '.join(systems[:-1]), systems[-1]][len(systems) < 2 :])}"
        )
    return lines


def python_help(releases: dict, rule: str, listed: list[str] | None) -> dict:
    """Why an installer finds no file: what PyPI has for this release, and which Python the error text shows."""
    exact = rule[2:] if re.fullmatch(f"=={NUMBER}", rule) and "*" not in rule else ""
    made = [version for version, systems in releases.items() if systems]  # oldest first
    version = next((one for one in releases if exact and _version(one) == _version(exact)), "")
    # These are final releases only, so nobody can say from them that a pre-release does not exist.
    if not version and not re.fullmatch(r"[0-9.]+", exact.split("+")[0]):
        version = ([one for one in made if rule and allows(one, rule)] or made or [""])[-1]
    python = releases.get(version, {})
    answer = {"version": version, "python": python, "near": [], "last": {}, "use": "", "yours": "", "fits": []}
    if python:
        for system in (system for system in SYSTEMS if system not in python):
            if has := [one for one in made if system in releases[one]]:
                answer["last"][system] = [has[-1], releases[has[-1]][system]]
        every = [_minors(spans) for spans in python.values()]
        # The Python of our own tests if it fits, or else the closest one.
        shared = set.intersection(*every) or every[0]
        answer["use"] = f"3.{min(shared, key=lambda minor: (abs(minor - 12), minor))}"
    else:
        older = [one for one in made if _version(one) < _version(exact)]
        newer = [one for one in made if _version(one) > _version(exact)]
        answer["near"] = [*older[-1:], *newer[:1]]
    if seen := [one for one in listed or [] if releases.get(one)]:
        answer["fits"] = [seen[0], seen[-1]]
        past = [one for one in made if _version(one) <= _version(seen[-1])]
        minors = {minor for one in made for spans in releases[one].values() for minor in _minors(spans)}
        # Every Python sees its own list of releases, so the list in the error text shows which Python it was.
        same = [minor for minor in minors for system in SYSTEMS
                if [one for one in past if minor in _minors(releases[one].get(system, ""))] == seen]  # fmt: skip
        answer["yours"] = f"3.{same[0]}" if len(set(same)) == 1 else ""
    return answer


def own_index(library: str, rule: str) -> str:
    """PyTorch keeps builds such as 2.4.1+cu121 on its own server and not on PyPI."""
    build = re.search(r"\+(cpu|xpu|cu[0-9]+|rocm[0-9.]+)$", rule)
    known = build and library in ("torch", "torchvision", "torchaudio")
    return f"https://download.pytorch.org/whl/{build[1]}" if known else ""


def closest(version: str, tested: list[str]) -> list[str]:
    """The tested versions that can answer for this one: first the same, then others from its minor release."""
    same = [t for t in tested if _version(t) == _version(version)]
    near = [t for t in tested if _minor(t) == _minor(version)]
    wide = [t for t in tested if version.isdigit() and t.split(".")[0] == version]
    return list(dict.fromkeys([*same, *near, *sorted(wide, key=_version, reverse=True)]))


def tested_versions(cells: dict, place: int) -> list[str]:
    """Every version in the results of a pair, newest first. Place 0 is the first library and 1 the second."""
    return sorted({key.split("|")[place] for key in cells}, key=_version, reverse=True)


def find(cells: dict, a: str, b: str) -> str | None:
    """The tested set that answers for these two versions."""
    ours = closest(a, tested_versions(cells, 0)), closest(b, tested_versions(cells, 1))
    return next((key for x in ours[0] for y in ours[1] if (key := f"{x}|{y}") in cells), None)


def allows(version: str, rule: str) -> bool | None:
    """Whether a version fits a rule such as >=2.26,<3. None if nobody can be sure, as for 2.26 with >=2.26.1."""
    plain = version.split("+")[0]
    limits = [re.fullmatch(r"(>=|<=|==|!=|<|>)([0-9]+(?:\.[0-9]+)*)", part) for part in rule.split(",")]
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", plain) or not all(limits):
        return None
    ends = [_version(plain), _version(plain if plain.count(".") > 1 else f"{plain}.99999")]
    fits = []
    for sign, limit in (part.groups() for part in limits):
        for way in (">=", "<=") if sign == "==" else (sign,):
            fits.append([COMPARE[way](end, _version(limit)) for end in ends])
    return True if all(map(all, fits)) else None if all(map(any, fits)) else False


@cache
def clash(*rules: str) -> bool:
    """Whether no version fits all of these rules, such as >=1,<2 and >=2."""
    both = ",".join(rules)
    starts = ["0", *re.findall(r"(?:>=|==|>)([0-9.]+)", both)]
    # If any version fits, then one of the lower limits does, or the first version after it.
    return all(allows(start + end, both) is False for start in starts for end in (".0.0", ".0.0.0.1"))


def _forbids(needs: dict, versions: dict[str, str]) -> tuple[list[str], str]:
    """The packages whose own rules forbid this set, and the reason."""
    a, b = versions
    rules = {name: needs.get(name, {}).get(version) for name, version in versions.items()}
    owners = [name for name, other in ((a, b), (b, a)) if rules[name] and allows(versions[other], rules[name]) is False]
    if owners:
        return owners, f"{owners[0]} {versions[owners[0]]} needs {b if owners[0] == a else a}{rules[owners[0]]}."
    for third, wanted in needs.get("through", {}).items():
        x, y = (wanted.get(name, {}).get(version) for name, version in versions.items())
        if x and y and clash(x, y):
            return [a, b], f"{a} {versions[a]} needs {third}{x} but {b} {versions[b]} needs {third}{y}."
    return [], ""


def apart(asks: dict, versions: dict[str, str]) -> str:
    """Why the packages themselves keep two releases apart, also for libraries that we never test together."""
    plain = {name: version.split("+")[0] for name, version in versions.items()}
    a, b = plain
    mine, theirs = (asks.get(name, {}).get(version, {}) for name, version in plain.items())
    needs = {a: {plain[a]: mine.get(b)}, b: {plain[b]: theirs.get(a)}}
    shared = {
        third: {a: {plain[a]: mine[third]}, b: {plain[b]: theirs[third]}} for third in sorted(mine) if third in theirs
    }
    return _forbids({**needs, "through": shared}, plain)[1]


def _swap(cells: dict, asked: dict[str, str], owners: list[str]) -> dict[str, str]:
    """The closest version of the other library that passed our test with one of these."""
    for owner in owners:
        place = [*asked].index(owner)
        other = [*asked][1 - place]
        rows = [key.split("|") for key, cell in cells.items() if cell["verdict"] == "works"]
        works = sorted((row[1 - place] for row in rows if row[place] == asked[owner]), key=_version)
        newer = [version for version in works if _version(version) > _version(asked[other])]
        if works:
            return {other: (newer or works[-1:])[0]}
    return {}


def _allowed(needs: dict, asked: dict[str, str], owners: list[str]) -> dict[str, str]:
    """The newest version of the other library that the packages themselves allow with each of these."""
    found = {}
    for other in (name for owner in owners for name in asked if name != owner):
        newest_first = sorted(needs.get(other, {}), key=_version, reverse=True)
        fits = (version for version in newest_first if not _forbids(needs, {**asked, other: version})[0])
        if version := next(fits, None):
            found[other] = version
    return found


def look_up(cells: dict, asked: dict[str, str], needs: dict) -> dict:
    """The tested set that answers for two versions, the package rule that forbids them, or what is around them."""
    plain = {name: version.split("+")[0] for name, version in asked.items()}
    exact = "|".join(plain.values())
    owners, reason = _forbids(needs, plain)
    if owners and exact not in cells:
        near = _swap(cells, plain, owners)
        fits = None if near else _allowed(needs, plain, owners)
        return {"refused": {"verdict": "conflict", "reason": reason, "near": near, **({"fits": fits} if fits else {})}}
    # A test that stopped at the rule of one release says nothing about another release whose own rule we know.
    beside = set()
    for key in (key for key, cell in cells.items() if cell["verdict"] == "conflict" and key != exact):
        stopped, _ = _forbids(needs, dict(zip(asked, key.split("|"), strict=True)))
        if stopped and all(plain[owner] in needs.get(owner, {}) for owner in stopped):
            beside.add(key)
    key = find({key: cell for key, cell in cells.items() if key not in beside}, *asked.values())
    return {"key": key} if key else {"around": around(cells, asked, beside)}


def around(cells: dict, asked: dict[str, str], beside: set[str] | frozenset[str] = frozenset()) -> dict | None:
    """What the tested sets on all sides of an untested one say. Nothing if a version is newer or older than ours."""
    sets = {}
    for wide in (False, True):  # look past the same minor release only if it has nothing to say
        sides = []
        for place, version in enumerate(asked.values()):
            often = Counter(key.split("|")[place] for key in cells)
            # A version that somebody asked for once has too few results to say anything about its neighbours.
            tested = [v for v in tested_versions(cells, place) if often[v] * 2 >= max(often.values())]
            here = _version(re.match(r"[0-9]*(?:\.[0-9]+)*", version)[0])
            newer, older = [v for v in tested if _version(v) > here], [v for v in tested if _version(v) < here]
            same = [v for v in closest(version, tested)[:1] if not wide or v == version.split("+")[0]]
            sides.append(same or (newer and older and [older[0], newer[-1]]) or [])
        corners = [(x, y) for x in sides[0] for y in sides[1]]
        if not all("|".join(corner) in cells for corner in corners):
            return None
        sets = {corner: cells["|".join(corner)] for corner in corners if "|".join(corner) not in beside}
        if sets:
            break
    if not sets:
        return None
    verdicts = {cell["verdict"] for cell in sets.values()}
    fixes = {tuple(cell.get("fix") or []) for cell in sets.values()}
    ends = [[v for v in side if any(corner[place] == v for corner in sets)] for place, side in enumerate(sides)]
    answer = {"from": [end[0] for end in ends], "to": [end[-1] for end in ends], "verdict": "unknown", "fix": []}
    if verdicts == {"works"}:
        answer["verdict"] = "works"
    elif verdicts <= {"breaks", "conflict"}:
        answer["verdict"] = "breaks"
    elif verdicts == {"fixable"} and len(fixes) == 1 and all(fixes):
        answer |= {"verdict": "fixable", "fix": [*fixes.pop()]}
    return answer


def _satisfies(version: str, sign: str, limit: str) -> bool:
    return _version(version) < _version(limit) if sign == "<" else _version(version) == _version(limit)


def settle(cell: dict, pins: dict[str, str]) -> dict:
    """A set that needs a pin is fine when the given versions already include that pin."""
    rules = [re.match(r"([\w.-]+?)(?:(==|<)(.+))?$", rule) for rule in cell.get("fix") or []]
    if cell["verdict"] != "fixable" or not rules or not all(rules):
        return cell
    done = all(
        (have := pins.get(normal(name))) and (not sign or _satisfies(have, sign, limit))
        for name, sign, limit in (rule.groups() for rule in rules)
    )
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


def _absent(one: dict, libraries: dict, get: Fetch) -> dict:
    """Everything that helps with one package that an installer could not find."""
    library = NICKNAMES.get(one["name"], one["name"])
    about = {"library": library, "asked": one["name"] + one["rule"], "url": f"{SITE}/errors/no-matching-distribution/"}
    if library != one["name"]:
        about["written"] = one["name"]
    if library in libraries:
        releases = get(f"pythons/{library}.json")["releases"]
        about |= python_help(releases, one["rule"], one["listed"])
        about |= {"index": own_index(library, one["rule"]), "url": f"{SITE}/libraries/{library}/#python"}
    return about


def check(text: str, get: Fetch = fetch) -> dict:
    """What we know about the versions in this text."""
    index = get("index.json")
    absent = [_absent(one, index["libraries"], get) for one in not_found(text)]
    pins = read_versions(text, list(index["libraries"]))
    results, missing = [], []
    for pair in index["pairs"]:
        a, b = pair["a"], pair["b"]
        if a not in pins or b not in pins:
            continue
        asked = {a: pins[a], b: pins[b]}
        file = get(f"pairs/{a}--{b}.json")
        cells, found = file["cells"], look_up(file["cells"], asked, file.get("needs", {}))
        if "around" in found:
            missing.append({"asked": asked, **found})
            continue
        if "refused" in found:
            results.append({**found["refused"], "asked": asked, "url": f"{SITE}/pairs/{a}-{b}/"})
            continue
        cell, (va, vb) = cells[found["key"]], found["key"].split("|")
        kept = {
            key: cell[key]
            for key in ("verdict", "fix", "near", "causes", "step", "reason", "error", "tested")
            if cell.get(key)
        }
        results.append({**settle(kept, pins), "asked": asked, "tested_versions": {a: va, b: vb},
                        "url": f"{SITE}/pairs/{a}-{b}/#{va}+{vb}"})  # fmt: skip
    tested = [{pair["a"], pair["b"]} for pair in index["pairs"]]
    others = [
        two for two in combinations([name for name in index["libraries"] if name in pins], 2) if {*two} not in tested
    ]
    asks = get("asks.json")["asks"] if others else {}
    for asked in ({a: pins[a], b: pins[b]} for a, b in others):
        if reason := apart(asks, asked):
            url = f"{SITE}/libraries/{next(iter(asked))}/"
            results.append({"verdict": "conflict", "reason": reason, "near": {}, "asked": asked, "url": url})
    results.sort(key=lambda result: ORDER.index(result["verdict"]))
    loose = loose_names(text, list(index["libraries"]), pins)
    return {"versions": pins, "not_found": absent, "results": results, "not_tested": missing, "no_exact_version": loose,
            "updated": index.get("updated", "")}  # fmt: skip


def remedy(fix: list[str]) -> str:
    """What to do in words: "pin a<2", or "add six" for a package that was missing."""
    pins = [line for line in fix if "<" in line or "=" in line]
    added = [line for line in fix if line not in pins]
    parts = [f"{verb} {' and '.join(lines)}" for verb, lines in (("add", added), ("pin", pins)) if lines]
    return " and ".join(parts) or "change one of the two versions"


def explain(text: str, get: Fetch = fetch) -> dict:
    """Known causes and fixes for the error in this text, plus a check of any versions in it."""
    report = check(text, get)
    del report["no_exact_version"]  # an error names libraries without a version all the time
    return {"errors": find_errors(text, get("errors.json")["errors"]), **report}


def no_file(one: dict) -> list[str]:
    """What to say about a package that an installer could not find."""
    library, version, asked = one["library"], one.get("version"), one["asked"]
    gone = version == "" and "==" in asked
    says = "there is no such release on PyPI" if gone else "nothing fits this Python or this computer"
    lines = [f"NO FILE {asked}: {says}"]
    if one.get("written"):
        lines.append(f"the package is called {library}, not {one['written']}")
    if one.get("index"):
        lines.append(f"PyPI has no such builds. PyTorch keeps them on its own server: --extra-index-url {one['index']}")
    if python := one.get("python"):
        lines += [f"{library} {version} has files for:", *(f"    {line}" for line in python_lines(python))]
        for system, (last, spans) in one["last"].items():
            lines.append(f"    {SYSTEMS[system]}: the last one was {library} {last} (Python {in_words(spans)})")
        if one["fits"]:
            first, newest = one["fits"]
            shows = f"your error shows Python {one['yours']}, which" if one["yours"] else "your Python"
            lines.append(f"{shows} can take {library} {first}{f' to {newest}' if newest != first else ''}")
        lines.append(f"to get {library} {version}: uv venv --python {one['use']}")
    elif version:
        lines.append(f"{library} {version} has no ready-made files, only its source code")
    if one.get("near"):
        lines.append(f"the closest: {' and '.join(one['near'])}")
    return [lines[0], *(f"        {line}" for line in [*lines[1:], one["url"]])]


def write_out(report: dict) -> str:
    """The report as plain text for a terminal."""
    lines = [line for one in report.get("not_found", []) for line in no_file(one)]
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
        for name, version in (result.get("fits") or {}).items():
            kept = " ".join(f"{other} {v}" for other, v in asked.items() if other != name)
            lines.append(f"        fits their rules, but we did not run it: {name} {version} with {kept}")
        if result["verdict"] != "works":
            lines.append(f"        {result['url']}")
    if len(fine) > 3:
        lines.append(f"ok      {len(fine)} other pairs work together")
        if close := sum(result["asked"] != result["tested_versions"] for result in fine):
            lines.append(f"        for {close} of them we ran a close version and not exactly yours")
    for untested in report["not_tested"]:
        name, near = " with ".join(f"{n} {v}" for n, v in untested["asked"].items()), untested["around"]
        if not near:
            lines.append(f"?       {name}: not tested yet")
            continue
        guess, does = {
            "works": ("not tested, probably works", "works"),
            "fixable": (f"not tested, probably fine after you {remedy(near['fix'])}", "needs that"),
            "breaks": ("not tested, probably fails", "fails"),
        }.get(near["verdict"], ("not tested yet", ""))
        lines.append(f"?       {name}: {guess}")
        spans = [low if low == high else f"{low} to {high}" for low, high in zip(near["from"], near["to"], strict=True)]
        where = " with ".join(f"{n} {span}" for n, span in zip(untested["asked"], spans, strict=True))
        those = "the closest set we tested" if near["from"] == near["to"] else "every set we tested around it"
        told = f"{those} {does}" if does else "the sets we tested around it disagree"
        lines.append(f"        {told}: {where}")
    if chosen := report.get("chosen_today"):
        picked = ", ".join(f"{name} {version}" for name, version in chosen.items())
        where = f" {report['chosen_for']}" if report.get("chosen_for") else ""
        lines.append(f"        your list has no exact version for these, and uv picks them today{where}: {picked}")
    if loose := report.get("no_exact_version"):
        lines.append(f"?       {', '.join(loose)}: no exact version in this list, so not checked")
        lines.append("        check a lock file or the output of pip freeze to see what you really get")
    if not lines:
        names = ", ".join(report["versions"]) or "none"
        lines.append(f"No tested pair in this list. Versions we could read: {names}.")
    return "\n".join(lines)
