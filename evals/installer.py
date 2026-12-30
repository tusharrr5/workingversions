"""How right are the answers? Compare random version lists with what the real installer says.

Usage: uv run python evals/installer.py [how many lists] [seed]

A list has 2 to 5 libraries with versions from about the same time, as in a real project. The checker reads the
published results. uv decides which versions fit together, and installs nothing.
"""

from __future__ import annotations

import json
import random
import subprocess
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from functools import cache

from packaging.version import Version

from compatlab import check

INSTALLER = ["uv", "pip", "compile", "-", "--quiet", "--no-header", "--no-annotate", "--only-binary", ":all:",
             "--python-version", "3.12", "--python-platform", "x86_64-manylinux_2_28"]  # fmt: skip


def lists(index: dict, get: check.Fetch, dice: random.Random, count: int) -> list[dict[str, str]]:
    versions, friends = defaultdict(set), defaultdict(set)
    for pair in index["pairs"]:
        a, b = pair["a"], pair["b"]
        friends[a].add(b)
        friends[b].add(a)
        for key in get(f"pairs/{a}--{b}.json")["cells"]:
            for name, version in zip((a, b), key.split("|"), strict=True):
                versions[name].add(version)
    known, found = sorted(versions), {}
    for _ in range(count):
        names, size, era = [dice.choice(known)], dice.randint(2, 5), dice.random()
        while len(names) < size:
            near = sorted(friends[dice.choice(names)])
            name = dice.choice(near if dice.random() < 0.8 else known)
            if name not in names:
                names.append(name)
        pins = {}
        for name in names:
            releases = sorted(versions[name], key=Version)
            place = round(era * (len(releases) - 1) + dice.gauss(0, 1.2))
            pins[name] = releases[max(0, min(len(releases) - 1, place))]
        found[json.dumps(pins, sort_keys=True)] = pins
    return list(found.values())


def compare(pins: dict[str, str], get: check.Fetch) -> tuple[str, bool]:
    text = "\n".join(f"{name}=={version}" for name, version in pins.items())
    report = check.check(text, get)
    refused = any(result["verdict"] == "conflict" for result in report["results"])
    says = "will not install" if refused else "no clash" if report["results"] else "no answer"
    return says, subprocess.run(INSTALLER, input=text, capture_output=True, text=True).returncode == 0


def main(count: int = 1000, seed: int = 1) -> None:
    get = cache(check.fetch)
    tried = lists(get("index.json"), get, random.Random(seed), count)
    get("asks.json")
    with ThreadPoolExecutor(8) as pool:
        answers = list(pool.map(lambda pins: compare(pins, get), tried))
    counts = Counter(answers)
    print(f"{len(tried)} different lists")
    print(f"{'the checker says':20}{'uv accepts':>12}{'uv refuses':>12}")
    for says in ("will not install", "no clash", "no answer"):
        print(f"{says:20}{counts[says, True]:>12}{counts[says, False]:>12}")
    for pins, (says, fits) in zip(tried, answers, strict=True):
        if (says, fits) in (("will not install", True), ("no clash", False)):
            print("WRONG" if fits else "MISSED", " ".join(f"{name}=={version}" for name, version in pins.items()))


if __name__ == "__main__":
    main(*map(int, sys.argv[1:]))
