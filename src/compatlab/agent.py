"""Find out why a set of versions fails, and what to pin so that it works.

The agent works the way a careful engineer does:

1. Look for the same error in its memory and try the fix that worked last time.
2. Go back in time: do these versions work with the packages from their release day?
3. Compare that working set with the failing one. Every package that changed is a suspect.
4. Rank the suspects, then test them until the smallest set of culprits is left.
5. Find the exact release of each culprit that broke things.
6. Prove the fix in a fresh environment.

A language model may choose the order in step 4. It never decides a verdict and never writes advice.
"""

from __future__ import annotations

import json
import re
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from packaging.utils import canonicalize_name
from packaging.version import Version

from .lab import Conflict, Lab, Lock, Untestable, now, signature
from .releases import Releases

BUDGET = 26

# Packages that libraries use without asking for them. An error message is not a safe source of names, so only
# these may be added: a failing library can never make us install something unknown.
FORGOTTEN = {
    "cv2": "opencv-python-headless",
    "einops": "einops",
    "google": "protobuf",
    "matplotlib": "matplotlib",
    "packaging": "packaging",
    "pandas": "pandas",
    "PIL": "pillow",
    "psutil": "psutil",
    "requests": "requests",
    "scipy": "scipy",
    "sentencepiece": "sentencepiece",
    "six": "six",
    "sklearn": "scikit-learn",
    "tiktoken": "tiktoken",
    "yaml": "pyyaml",
}


@dataclass(frozen=True)
class Suspect:
    name: str
    old: str
    new: str


@dataclass
class Finding:
    verdict: str
    fix: list[str] = field(default_factory=list)
    causes: list[dict] = field(default_factory=list)
    lock: Lock | None = None
    trace: list[dict] = field(default_factory=list)
    ranks: dict | None = None


def _day_after(uploaded: str) -> str:
    moment = datetime.fromisoformat(uploaded.replace("Z", "+00:00")) + timedelta(days=1)
    return moment.strftime("%Y-%m-%dT00:00:00Z")


class OutOfBudget(Exception):
    pass


Ranker = Callable[[dict, list[Suspect]], list[str]]


def rank_by_rules(error: dict, suspects: list[Suspect]) -> list[str]:
    """Named in the error first, then seen in the traceback, then big version jumps."""
    message = canonicalize_name(f"{error['message']} {error['final']}")
    seen = [canonicalize_name(name) for name in error["packages"]]

    def score(suspect: Suspect) -> int:
        points = 8 if suspect.name in message else 0
        if suspect.name in seen:
            points += max(1, 6 - seen.index(suspect.name))
        if Version(suspect.old).major != Version(suspect.new).major:
            points += 2
        return points

    return [s.name for s in sorted(suspects, key=score, reverse=True)]


class ModelRanker:
    """Asks a small open model, running on this machine, which package is the likely cause."""

    def __init__(self, url: str):
        self.url = url

    def __call__(self, error: dict, suspects: list[Suspect]) -> list[str]:
        names = [s.name for s in suspects]
        changes = "\n".join(f"- {s.name}: {s.old} -> {s.new}" for s in suspects)
        lines = "\n".join(error["traceback"].splitlines()[-14:])
        question = (
            f"A Python test passed with the old versions and fails with the new ones.\n\nError:\n{error['type']}: "
            f"{error['message'][:500]}\n\nEnd of the traceback:\n{lines}\n\nPackages that changed:\n{changes}\n\n"
            "Which package updates most likely caused this error? List up to five, most likely first."
        )
        order = {"type": "array", "items": {"enum": names}, "minItems": 1, "maxItems": min(5, len(names))}
        schema = {"type": "object", "properties": {"order": order}, "required": ["order"]}
        body = {
            "messages": [{"role": "user", "content": question}],
            "temperature": 0,
            "max_tokens": 200,
            "chat_template_kwargs": {"enable_thinking": False},
            "response_format": {"type": "json_schema", "json_schema": {"name": "order", "schema": schema}},
        }
        request = urllib.request.Request(
            f"{self.url}/v1/chat/completions", json.dumps(body).encode(), {"content-type": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=240) as reply:
            answer = json.load(reply)["choices"][0]["message"]["content"]
        return [name for name in dict.fromkeys(json.loads(answer)["order"]) if name in names]


class Investigation:
    """One failing set of versions."""

    def __init__(
        self, lab: Lab, releases: Releases, *, pins: list[str], extras: list[str], probe: str, lock: Lock,
        error: dict, memory: dict[str, list[dict]] | None = None, model: Ranker | None = None, budget: int = BUDGET,
    ):  # fmt: skip
        self.lab, self.releases = lab, releases
        self.pins, self.requirements, self.probe = pins, [*pins, *extras], probe
        self.extras, self.lock, self.error = extras, lock, error
        self.memory = {} if memory is None else memory
        self.model, self.budget = model, budget
        self.signature = signature(error)
        self.trace: list[dict] = []
        self.runs = 0
        self.base: Lock | None = None

    def solve(self) -> Finding:
        try:
            finding = self._remember() or self._add_what_is_missing() or self._find_cause()
            if finding is None and self.base is None:
                finding = self._blame_a_pin()
        except OutOfBudget:
            finding = None
        if finding is None:
            # We know a set that works, even if we could not shrink the difference to a short fix.
            finding = Finding("fixable", lock=self.base) if self.base else Finding("breaks")
        finding.trace = self.trace
        return finding

    # ------------------------------------------------------------ the steps

    def _remember(self) -> Finding | None:
        for known in self.memory.get(self.signature, [])[:3]:
            lock = self._attempt("Try the fix that worked for this error before", known["fix"])
            if lock:
                return Finding("fixable", known["fix"], known["causes"], lock)
        return None

    def _add_what_is_missing(self) -> Finding | None:
        """Some libraries use a package without asking for it. Then adding that package is the whole fix."""
        missing = re.search(r"No module named '(\w+)", self.error["message"])
        package = FORGOTTEN.get(missing[1]) if missing else None
        if not package or package in self.lock.versions() or not self._attempt(f"Add {package}", [package]):
            return None
        lock = self._attempt("Prove the fix in a fresh environment", [package], fresh=True)
        if not lock:
            return None
        self.memory.setdefault(self.signature, []).append({"fix": [package], "causes": []})
        return Finding("fixable", [package], [], lock)

    def _find_cause(self) -> Finding | None:
        self.base = self._go_back_in_time()
        if self.base is None:
            return None
        suspects = self._suspects(self.base)
        if not suspects:
            return None
        order, ranks = self._rank(suspects)
        culprits = self._smallest(order)
        causes, bounds = [], []
        for culprit in culprits:
            others = [f"{c.name}=={c.old}" for c in culprits if c is not culprit]
            good, bad = self._edge(culprit, others)
            bounds.append(f"{culprit.name}<{bad}")
            released = self.releases.uploaded(culprit.name, bad)[:10]
            causes.append({"package": culprit.name, "last_good": good, "first_bad": bad, "released": released})
        for fix in (bounds, [f"{c.name}=={c.old}" for c in culprits]):
            lock = self._attempt("Prove the fix in a fresh environment", fix, fresh=True)
            if lock:
                self.memory.setdefault(self.signature, []).append({"fix": fix, "causes": causes})
                if ranks:
                    ranks = {who: [names.index(c.name) + 1 for c in culprits] for who, names in ranks.items()}
                return Finding("fixable", fix, causes, lock, ranks=ranks)
        return None

    def _blame_a_pin(self) -> Finding | None:
        """Nothing around the two versions helps, so the newer one is the cause. Find the release that started it."""
        if len(self.pins) != 2:
            return None
        (uploaded, older), (_, newer) = sorted((self.releases.uploaded(*pin.split("==")), pin) for pin in self.pins)
        name, version = newer.split("==")
        self.requirements = [older, *self.extras]
        for known in self.memory.get(self.signature, []):
            for cause in known["causes"]:
                if cause["package"] == name and Version(cause["last_good"]) < Version(version):
                    good, bad = cause["last_good"], cause["first_bad"]
                    if self._attempt(f"Try {name}=={good}", [f"{name}=={good}"]) and (
                        bad == version or not self._attempt(f"Try {name}=={bad}", [f"{name}=={bad}"])
                    ):
                        return Finding("breaks", causes=[cause])
        try:
            era = self.lab.resolve([older, name, *self.extras], before=_day_after(uploaded)).versions()
        except (Conflict, Untestable):
            return None
        old = era.get(canonicalize_name(name))
        if not old or Version(old) >= Version(version):
            return None
        if not self._attempt(f"Use {name} {old}, the newest when {older} came out", [f"{name}=={old}"]):
            return None
        good, bad = self._edge(Suspect(name, old, version), [])
        if not self._attempt("Prove it in a fresh environment", [f"{name}<{bad}"], fresh=True):
            return None
        cause = {"package": name, "last_good": good, "first_bad": bad}
        cause["released"] = self.releases.uploaded(name, bad)[:10]
        self.memory.setdefault(self.signature, []).append({"fix": [f"{name}<{bad}"], "causes": [cause]})
        return Finding("breaks", causes=[cause])

    def _go_back_in_time(self) -> Lock | None:
        """Use the packages from the day each pinned version came out, wherever they still fit."""
        if not self.pins:
            return self._go_back_by_weeks()
        dated = []
        for pin in self.pins:
            name, version = pin.split("==")
            dated.append((self.releases.uploaded(name, version), pin))
        tried = {self.lock.id}
        for uploaded, pin in sorted(dated):
            # Everything that existed by then, so packages needed by either library go back as well.
            existing = [other for when, other in dated if when[:10] <= uploaded[:10]]
            try:
                era = self.lab.resolve([*existing, *self.extras], before=_day_after(uploaded))
                lock = self.lab.resolve(self.requirements, prefer=era)
            except (Conflict, Untestable):
                continue
            if lock.id in tried:
                continue
            tried.add(lock.id)
            if self._run(f"Use the other packages as they were on {uploaded[:10]}, when {pin} came out", lock):
                return lock
        return None

    def _go_back_by_weeks(self) -> Lock | None:
        """For a set with nothing pinned: when did the newest versions last work together?"""
        for days in (10, 30, 75, 150, 300):
            moment = datetime.now(UTC) - timedelta(days=days)
            try:
                lock = self.lab.resolve(self.requirements, before=moment.strftime("%Y-%m-%dT00:00:00Z"))
            except (Conflict, Untestable):
                continue
            if self._run(f"Use the newest versions from {days} days ago", lock):
                return lock
        return None

    def _suspects(self, base: Lock) -> list[Suspect]:
        old, new = base.versions(), self.lock.versions()
        pinned = {canonicalize_name(pin.split("==")[0]) for pin in self.pins}
        return [
            Suspect(name, old[name], new[name])
            for name in new
            if name in old and name not in pinned and Version(old[name]) < Version(new[name])
        ]

    def _rank(self, suspects: list[Suspect]) -> tuple[list[Suspect], dict]:
        ranks = {"rules": rank_by_rules(self.error, suspects)}
        order = ranks["rules"]
        if self.model:
            try:
                first = self.model(self.error, suspects)
                order = [*first, *(name for name in order if name not in first)]
                ranks["model"] = order
            except (OSError, ValueError, KeyError) as problem:
                self._note("Ask the model for likely causes", f"no answer ({type(problem).__name__}), using rules")
        by_name = {s.name: s for s in suspects}
        self._note(f"Compare with the failing set: {len(suspects)} packages changed", f"first suspect: {order[0]}")
        return [by_name[name] for name in order], ranks

    def _smallest(self, order: list[Suspect]) -> list[Suspect]:
        """The fewest packages that must go back to their old version for the test to pass."""
        found: list[Suspect] = []
        pool = list(order)
        while pool:
            low, high, size = 1, len(pool), 1
            while size < high and not self._old(found + pool[:size]):
                low, size = size + 1, min(size * 2, high)
            high = size
            while low < high:
                middle = (low + high) // 2
                if self._old(found + pool[:middle]):
                    high = middle
                else:
                    low = middle + 1
            found.append(pool[high - 1])
            pool = pool[: high - 1]
            if not pool or self._old(found):
                break
        return found

    def _edge(self, culprit: Suspect, others: list[str]) -> tuple[str, str]:
        """The last release that works and the first one that does not."""
        versions = self.releases.between(culprit.name, culprit.old, culprit.new)
        good, bad = 0, len(versions) - 1
        while bad - good > 1:
            middle = (good + bad) // 2
            pin = f"{culprit.name}=={versions[middle]}"
            if self._attempt(f"Try {pin}", [*others, pin]):
                good = middle
            else:
                bad = middle
        return versions[good], versions[bad]

    # ------------------------------------------------------------ running things

    def _old(self, suspects: list[Suspect]) -> bool:
        names = ", ".join(s.name for s in suspects[:3]) + (
            f" and {len(suspects) - 3} more" if len(suspects) > 3 else ""
        )
        return bool(self._attempt(f"Put back the old {names}", [f"{s.name}=={s.old}" for s in suspects]))

    def _attempt(self, what: str, pins: list[str], *, fresh: bool = False) -> Lock | None:
        try:
            lock = self.lab.resolve([*self.requirements, *pins], prefer=None if fresh else self.lock)
        except (Conflict, Untestable):
            self._note(what, "cannot be installed", pins)
            return None
        return lock if self._run(what, lock, pins, fresh=fresh) else None

    def _run(self, what: str, lock: Lock, pins: list[str] | None = None, *, fresh: bool = False) -> bool:
        if self.runs >= self.budget:
            self._note("Stop here", "test budget used up")
            raise OutOfBudget
        self.runs += 1
        try:
            outcome = self.lab.run(lock, self.probe, fresh=fresh)
        except Untestable as problem:
            self._note(what, f"could not be tested: {problem}", pins)
            return False
        self._note(what, "passes" if outcome.ok else f"fails: {signature(outcome.error)[:140]}", pins)
        return outcome.ok

    def _note(self, action: str, result: str, pins: list[str] | None = None) -> None:
        self.trace.append({"action": action, "result": result, **({"pins": pins} if pins and len(pins) <= 3 else {})})


def judge(lab: Lab, releases: Releases, job: dict, *, memory: dict, model: Ranker | None = None) -> dict:
    """Test one set of versions and, if it fails, find out what to pin."""
    result = {**{key: job[key] for key in ("pair", "recipe", "a", "b") if key in job}, "tested": now()}
    pins, extras, probe = job["pins"], job["extras"], job["probe"]
    try:
        lock = lab.resolve([*pins, *extras])
    except Conflict as problem:
        for pin in pins:  # is it the pair, or is one of them impossible here on its own?
            try:
                lab.resolve([pin])
            except (Conflict, Untestable):
                return {**result, "raw": "unknown", "reason": f"{pin} cannot be installed here on its own"}
        return {**result, "raw": "conflict", "reason": str(problem)}
    except Untestable as problem:
        return {**result, "raw": "unknown", "reason": str(problem)}
    result["lock"] = lock.text.split()
    if job.get("last") == lock.id:
        return {**result, "raw": "same"}
    try:
        outcome = lab.run(lock, probe)
        if outcome.ok:
            return {**result, "raw": "works"}
        if lab.run(lock, probe, fresh=True).ok:
            return {**result, "raw": "unknown", "reason": "Failed once and passed once, so we make no claim"}
    except Untestable as problem:
        return {**result, "raw": "unknown", "reason": str(problem)}
    finding = Investigation(
        lab,
        releases,
        pins=pins,
        extras=extras,
        probe=probe,
        lock=lock,
        error=outcome.error,
        memory=memory,
        model=model,
    ).solve()
    return {
        **result,
        "raw": finding.verdict,
        "step": outcome.step,
        "error": outcome.error,
        "fix": finding.fix,
        "causes": finding.causes,
        "trace": finding.trace,
        **({"fixed_lock": finding.lock.text.split()} if finding.lock else {}),
        **({"ranks": finding.ranks} if finding.ranks else {}),
    }
