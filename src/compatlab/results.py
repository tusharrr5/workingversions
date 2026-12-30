"""Choose what to test, and turn raw results into published data."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from packaging.utils import canonicalize_name
from packaging.version import Version

from .agent import ModelRanker, judge
from .lab import Lab, Lock, Untestable, now, signature, slugify
from .releases import Release, Releases, fetch

# Public download counts per version, from ClickHouse's copy of the PyPI statistics.
DOWNLOADS = "https://sql-clickhouse.clickhouse.com/?user=demo"
REQUESTS_A_DAY = 5
ALWAYS_FRESH = 150
KNOWN = ("works", "fixable", "breaks", "conflict")


def load(path: Path, default=None):
    return json.loads(path.read_text()) if path.exists() else default


def save(path: Path, value) -> None:
    """One entry per line, so that a nightly change is easy to read in Git."""
    path.parent.mkdir(parents=True, exist_ok=True)

    def compact(item):
        return json.dumps(item, ensure_ascii=False, separators=(", ", ": "))

    parts = []
    for key, item in value.items():
        if isinstance(item, dict) and item:
            rows = ",\n".join(f"    {compact(k)}: {compact(v)}" for k, v in item.items())
            parts.append(f"  {compact(key)}: {{\n{rows}\n  }}")
        else:
            parts.append(f"  {compact(key)}: {compact(item)}")
    path.write_text("{\n" + ",\n".join(parts) + "\n}\n")


def name_of(pair: dict) -> str:
    return f"{pair['a']}--{pair['b']}"


# ---------------------------------------------------------------- which versions


def minor(version: str) -> str:
    parsed = Version(version)
    return f"{parsed.major}.{parsed.minor}"


def downloads(names: list[str]) -> dict[str, dict[str, int]]:
    listed = ",".join(f"'{name}'" for name in names)
    query = (
        "SELECT project, version, sum(count) FROM pypi.pypi_downloads_per_day_by_version "
        f"WHERE project IN ({listed}) AND date > today() - 30 GROUP BY project, version FORMAT JSONCompactEachRow"
    )
    counts: dict[str, dict[str, int]] = {}
    for line in fetch(DOWNLOADS, data=query.encode()).decode().splitlines():
        project, version, count = json.loads(line)
        counts.setdefault(project, {})[version] = int(count)
    return counts


def choose_versions(
    releases: list[Release], counts: dict[str, int], keep: int, current: list[str] = (), also: list[str] = ()
) -> list[dict]:
    """The most installed minor versions plus the three newest, each shown by one release."""
    groups: dict[str, list[Release]] = {}
    for release in releases:
        groups.setdefault(minor(release.version), []).append(release)
    total = sum(counts.values()) or 1
    weight = {name: sum(counts.get(r.version, 0) for r in group) for name, group in groups.items()}
    names = list(groups)
    picked = set(names[-3:])
    for name in sorted(names, key=weight.get, reverse=True):
        if len(picked) >= keep:
            break
        picked.add(name)
    picked |= {name for name in names if name in also}  # older versions people still get stuck on
    chosen = []
    for name in names:
        if name not in picked:
            continue
        group = groups[name]
        kept = [r for r in group if r.version in current]
        if name == names[-1]:
            release = group[-1]
        else:
            release = kept[-1] if kept else max(group, key=lambda r: (counts.get(r.version, 0), Version(r.version)))
        share = round(weight[name] / total, 4)
        chosen.append({"version": release.version, "released": release.date, "share": share})
    return chosen


def refresh(catalog: dict, data: Path, releases: Releases) -> dict:
    """Update the list of versions to test from PyPI and its download counts."""
    before = load(data / "versions.json", {"libraries": {}})["libraries"]
    names = list(catalog["libraries"])
    try:
        counts = downloads(names)
    except (OSError, ValueError):  # keep yesterday's choice, but still pick up new releases
        counts = {n: {v["version"]: int(v["share"] * 1e6) for v in lib["versions"]} for n, lib in before.items()}
    libraries = {}
    for name in names:
        current = [v["version"] for v in before.get(name, {}).get("versions", [])]
        mine = counts.get(name, {})
        library = catalog["libraries"][name]
        versions = choose_versions(releases.of(name), mine, library["keep"], current, library.get("also", []))
        libraries[name] = {"downloads": sum(mine.values()), "versions": versions}
    result = {"updated": now(), "libraries": libraries}
    save(data / "versions.json", result)
    return result


# ---------------------------------------------------------------- what to test tonight


def _without_answer(cell: dict | None) -> bool:
    """Is there still something to find out: a fix, or the release that made the fix necessary?"""
    if not cell or cell["raw"] in ("works", "conflict"):
        return False
    only_adds_a_package = cell.get("fix") and not any(sign in line for line in cell["fix"] for sign in "<=")
    return cell["raw"] != "fixable" or not (cell.get("causes") or only_adds_a_package)


def plan(catalog: dict, versions: dict, data: Path, *, budget: int, shards: int, only: str = "") -> list[list[dict]]:
    """New sets first, then unanswered ones, then the most used and the longest untested."""
    share = {(name, v["version"]): v["share"] for name, lib in versions["libraries"].items() for v in lib["versions"]}
    jobs = []
    for pair in catalog["pairs"]:
        name = name_of(pair)
        if only not in ("", "failing", name):
            continue
        cells = (load(data / "pairs" / f"{name}.json") or {}).get("cells", {})
        for a in versions["libraries"][pair["a"]]["versions"]:
            for b in versions["libraries"][pair["b"]]["versions"]:
                old = cells.get(f"{a['version']}|{b['version']}")
                if only == "failing" and not _without_answer(old):
                    continue
                job = make_job(pair, a["version"], b["version"])
                if old and old["raw"] in KNOWN and old.get("lock") and only != "failing":
                    job["last"] = old["lock"]
                used = share[pair["a"], a["version"]] * share[pair["b"], b["version"]]
                jobs.append((job, old, used))
    popular = {id(job) for job, _, _ in sorted(jobs, key=lambda item: -item[2])[:ALWAYS_FRESH]}

    def urgency(item):
        job, old, used = item
        if old is None:
            return (0, "", -used)
        if id(job) in popular:
            return (1, "", -used)
        return (2 if old["raw"] == "unknown" else 3, old["tested"], -used)

    chosen = [job for job, _, _ in sorted(jobs, key=urgency)[:budget]]
    order = {name_of(pair): i for i, pair in enumerate(catalog["pairs"])}
    chosen.sort(key=lambda job: (order[job["pair"]], Version(job["a"]), Version(job["b"])))
    for slug, recipe in catalog["recipes"].items():
        if not only or only == slug:
            chosen.insert(
                0,
                {
                    "recipe": slug,
                    "probe": recipe["probe"],
                    "pins": [],
                    "extras": recipe["packages"],
                    "cost": 6,
                },
            )
    return [part for part in split(chosen, shards) if part]


def make_job(pair: dict, a: str, b: str) -> dict:
    return {
        "pair": name_of(pair), "a": a, "b": b, "probe": pair["probe"], "pins": [f"{pair['a']}=={a}", f"{pair['b']}=={b}"],
        "extras": pair["with"], "cost": 4 if pair.get("heavy") else 1,
    }  # fmt: skip


def read_request(catalog: dict, releases, body: str, recent: int = 0) -> tuple[dict | None, str]:
    """Turn an issue written by a stranger into one job, or say why not. Only names from the catalog get through."""
    if recent > REQUESTS_A_DAY:
        return None, f"That is more than {REQUESTS_A_DAY} requests in one day. Please send the rest tomorrow."
    asked = {}
    for name, version in re.findall(r"^([A-Za-z0-9][\w.-]{0,60})==(\d[\w.]{0,20})\s*$", body, re.M):
        if (known := canonicalize_name(name)) in catalog["libraries"]:
            asked.setdefault(known, version)
    pair = next((p for p in catalog["pairs"] if {p["a"], p["b"]} <= set(asked)), None)
    if pair is None:
        pairs = ", ".join(f"{p['a']} with {p['b']}" for p in catalog["pairs"])
        return (
            None,
            f"Please name two libraries that we test together, one per line, like `openai==1.40.0`. We test: {pairs}.",
        )
    for name in (pair["a"], pair["b"]):
        if asked[name] not in {release.version for release in releases.of(name)}:
            return (
                None,
                f"There is no {name} {asked[name]} that installs on Python 3.12 for Linux. Please check the number.",
            )
    return make_job(pair, asked[pair["a"]], asked[pair["b"]]), ""


def split(jobs: list[dict], shards: int) -> list[list[dict]]:
    """Neighbouring jobs stay together, because they share downloads and lessons learned."""
    total, parts, spent = sum(job["cost"] for job in jobs), [[] for _ in range(shards)], 0
    for job in jobs:
        parts[min(shards - 1, spent * shards // max(total, 1))].append(job)
        spent += job["cost"]
    return parts


def lessons(data: Path) -> dict[str, list[dict]]:
    """Fixes that worked before, for the agent to try first."""
    known = (load(data / "errors.json") or {}).get("errors", {})
    return {entry["signature"]: list(entry["fixes"]) for entry in known.values() if entry["fixes"]}


def run_jobs(jobs: list[dict], out: Path, *, data: Path, minutes: float, workers: int, model_url: str = "") -> int:
    releases = Releases()
    lab, memory = Lab(releases), lessons(data)
    model = ModelRanker(model_url) if model_url else None
    deadline, guard = time.monotonic() + minutes * 60, threading.Lock()
    out.parent.mkdir(parents=True, exist_ok=True)

    def work(job: dict) -> bool:
        if time.monotonic() > deadline:
            return False
        started = time.monotonic()
        with guard:
            if shutil.disk_usage(out.parent).free < 5e9:  # finished PyTorch builds are the big ones
                subprocess.run(["uv", "cache", "clean", "--quiet", "torch"], capture_output=True)
        try:
            result = judge(lab, releases, job, memory=memory, model=model)
        except (Untestable, OSError, ValueError, StopIteration, subprocess.TimeoutExpired) as problem:
            reason = f"{type(problem).__name__}: {problem}"[:300]
            named = {key: job[key] for key in ("pair", "recipe", "a", "b") if key in job}
            result = {**named, "raw": "unknown", "reason": reason, "tested": now()}
        result["seconds"] = round(time.monotonic() - started, 1)
        with guard, out.open("a") as file:
            file.write(json.dumps(result) + "\n")
        label = job.get("recipe") or f"{job['pair']} {job['a']} {job['b']}"
        print(
            f"{result['raw']:9} {result['seconds']:6}s  {label}  {' '.join(result.get('fix', []))}",
            flush=True,
        )
        return True

    with ThreadPoolExecutor(workers) as pool:
        return sum(pool.map(work, jobs))


# ---------------------------------------------------------------- publishing


def merge(catalog: dict, data: Path, results: list[dict], run: str = "") -> dict:
    """Add new results to the published data and decide what we can honestly claim."""
    book = load(data / "errors.json", {"errors": {}})
    errors = book["errors"]
    pairs = {}
    for pair in catalog["pairs"]:
        fresh = {
            "a": pair["a"],
            "b": pair["b"],
            "probe": pair["probe"],
            "with": pair["with"],
            "checked": "",
            "cells": {},
        }
        pairs[name_of(pair)] = load(data / "pairs" / f"{name_of(pair)}.json", fresh)
    locks = {name: load(data / "locks" / f"{name}.json", {"locks": {}})["locks"] for name in [*pairs, "recipes"]}
    recipes = load(data / "recipes.json", {"recipes": {}})["recipes"]

    for result in results:
        group = "recipes" if "recipe" in result else result["pair"]
        if group not in locks:
            continue
        if group != "recipes":
            pairs[group]["checked"] = max(pairs[group]["checked"], result["tested"])
        if result["raw"] == "same":
            continue
        entry = _entry(result, locks[group], errors, run)
        if group == "recipes":
            recipes.setdefault(result["recipe"], {"history": []})
            recipes[result["recipe"]] = _remember_recipe(recipes[result["recipe"]], entry)
        else:
            key = f"{result['a']}|{result['b']}"
            old = pairs[group]["cells"].get(key)
            if entry["raw"] == "unknown" and old and old["raw"] in KNOWN:
                continue  # a network problem tonight does not erase what we proved before
            pairs[group]["cells"][key] = entry

    be_fair(pairs)
    for name, pair in pairs.items():
        used = {cell.get(kind) for cell in pair["cells"].values() for kind in ("lock", "fixed_lock")}
        locks[name] = {key: value for key, value in locks[name].items() if key in used}
        if pair["cells"]:
            pair["cells"] = dict(
                sorted(pair["cells"].items(), key=lambda item: [Version(v) for v in item[0].split("|")])
            )
            save(data / "pairs" / f"{name}.json", pair)
            save(data / "locks" / f"{name}.json", {"locks": locks[name]})
    if recipes:
        save(data / "recipes.json", {"recipes": recipes})
        save(data / "locks" / "recipes.json", {"locks": locks["recipes"]})
    known = [cell for pair in pairs.values() for cell in pair["cells"].values() if cell["verdict"] != "unknown"]
    known += [entry for recipe in recipes.values() for entry in recipe["history"]]
    seen = {result.get("error") for result in known}
    book = {slug: {**errors[slug], "fixes": _fixes(slug, known)} for slug in sorted(errors) if slug in seen}
    save(data / "errors.json", {"errors": book})
    return pairs


def _entry(result: dict, locks: dict, errors: dict, run: str) -> dict:
    entry = {"verdict": result["raw"], "raw": result["raw"], "tested": result["tested"]}
    for kind in ("lock", "fixed_lock"):
        if result.get(kind):
            lock = Lock.parse("\n".join(result[kind]))
            locks[lock.id] = result[kind]
            entry[kind] = lock.id
    for key in ("reason", "step", "fix", "causes", "trace", "ranks"):
        if result.get(key):
            entry[key] = result[key]
    if result.get("error"):
        entry["error"] = _file_error(errors, result)
    if run:
        entry["run"] = run
    return entry


def _file_error(errors: dict, result: dict) -> str:
    """Store an error once and return its address."""
    error, mark = result["error"], signature(result["error"])
    slug = slugify(mark) or "error"
    if slug in errors and errors[slug]["signature"] != mark:
        slug = f"{slug[:80]}-{hashlib.sha256(mark.encode()).hexdigest()[:6]}"
    known = errors.setdefault(slug, {"signature": mark, "first_seen": result["tested"]})
    known.update({key: error[key] for key in ("type", "message", "final", "packages", "traceback")})
    known["step"] = result.get("step")
    return slug


def _fixes(slug: str, results: list[dict]) -> list[dict]:
    """What solves this error in the results we have today, the fix that helped the most sets first."""
    found: dict[str, list] = {}
    for result in results:
        causes = result.get("causes") or []
        # When one of the two versions is to blame, the fix is to hold that library back.
        fix = result.get("fix") or [f"{c['package']}<{c['first_bad']}" for c in causes]
        if result.get("error") == slug and fix:
            entry = {"fix": fix, "causes": causes}
            found.setdefault(json.dumps(entry, sort_keys=True), [0, entry])[0] += 1
    return [entry for _, entry in sorted(found.values(), key=lambda item: (-item[0], len(item[1]["fix"])))]


def _remember_recipe(recipe: dict, entry: dict) -> dict:
    history = [old for old in recipe["history"] if old["tested"] != entry["tested"]]
    return {"history": [entry, *history][:60]}


def in_short(reason: str, a: str, va: str, b: str, vb: str) -> str:
    """The installer explains a refusal in several long sentences. Say it in one, or nothing if we are not sure."""
    needs = {}
    for name, version in ((a, va), (b, vb)):
        asks = rf"(?<![\w.-]){re.escape(name)}[=>]={re.escape(version)}(?:\+\w+)? depends on ([\w.-]+)([<>=!~][^\s]*)"
        if found := re.search(asks, reason):
            needs[name] = (f"{name} {version}", found[1], found[2].rstrip(",."))
    for name, other in ((a, b), (b, a)):
        if name in needs and needs[name][1] == other:
            return f"{needs[name][0]} needs {other}{needs[name][2]}."
    if len(needs) == 2 and needs[a][1] == needs[b][1]:
        return " but ".join(f"{who} needs {what}{which}," for who, what, which in needs.values()).rstrip(",") + "."
    return ""


def be_fair(pairs: dict) -> None:
    """Blame a pair only if both versions passed this same test in some other set, or the agent found the release."""
    proven = set()
    for pair in pairs.values():
        for key, cell in pair["cells"].items():
            if cell["raw"] in ("works", "fixable"):
                a, b = key.split("|")
                proven |= {(pair["probe"], pair["a"], a), (pair["probe"], pair["b"], b)}
    for pair in pairs.values():
        for key, cell in pair["cells"].items():
            a, b = key.split("|")
            fair = bool(cell.get("causes")) or {(pair["probe"], pair["a"], a), (pair["probe"], pair["b"], b)} <= proven
            cell["verdict"] = "unknown" if cell["raw"] == "breaks" and not fair else cell["raw"]
            if cell["raw"] == "conflict" and (why := in_short(cell.get("reason", ""), pair["a"], a, pair["b"], b)):
                cell["why"] = why
            if cell["raw"] == "breaks":
                alone = [f"{n} {v}" for n, v in ((pair["a"], a), (pair["b"], b)) if (pair["probe"], n, v) not in proven]
                cell["reason"] = "" if fair else f"{' and '.join(alone)} failed this test in every set we tried."
