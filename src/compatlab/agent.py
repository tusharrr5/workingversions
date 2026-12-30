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

BUDGET = 40

# Packages that libraries use without asking for them. An error message is not a safe source of names, so only
# these may be added: a failing library can never make us install something unknown.
FORGOTTEN = {
    "cv2": "opencv-python-headless",
    "distutils": "setuptools",
    "einops": "einops",
    "google": "protobuf",
    "matplotlib": "matplotlib",
    "packaging": "packaging",
    "pandas": "pandas",
    "PIL": "pillow",
    "pkg_resources": "setuptools<81",
    "psutil": "psutil",
    "requests": "requests",
    "scipy": "scipy",
    "sentencepiece": "sentencepiece",
    "setuptools": "setuptools",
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


def _forgotten(error: dict) -> str:
    """The package to add when a library uses something it did not ask for."""
    missing = re.search(r"No module named '(\w+)", error["message"])
    return FORGOTTEN.get(missing[1], "") if missing else ""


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
        self.helpers: list[str] = []  # forgotten packages that old releases turned out to need
        self.freed = ""  # the pin we may replace, once we know that nothing around the two versions helps
        self.tried = {lock.id}
        self.last: dict | None = None  # the error of the last run, or None if it passed or could not run
        self.known: Finding | None = None  # a fix that helps, while we still look for the release behind it

    def solve(self) -> Finding:
        try:
            finding = self._remember() or self._add_what_is_missing() or self._find_cause()
            if finding is None and self.base is None:
                finding = self._blame_a_pin()
        except OutOfBudget:
            finding = None
        if finding is None:
            # We may know a set that works, even if we could not shrink the difference to a short fix.
            finding = self.known or (Finding("fixable", lock=self.base) if self.base else Finding("breaks"))
        finding.trace = self.trace
        return finding

    # ------------------------------------------------------------ the steps

    def _remember(self) -> Finding | None:
        for known in self._lessons()[:5]:
            lock = self._attempt("Try the fix that worked for this error before", known["fix"], fresh=True)
            if not lock:
                continue
            if not known["causes"] and not set(known["fix"]) <= set(FORGOTTEN.values()):
                # It helps, but we never found the release behind it. Start the search from the set that passed.
                self.known = Finding("fixable", known["fix"], [], lock)
                return self._narrow_down(lock) or self.known
            if all(lock.versions().get(c["package"]) == c["last_good"] for c in known["causes"]):
                self.helpers = [line for line in known["fix"] if line in FORGOTTEN.values()]
                causes = self._still_first(known["causes"])
                self.helpers = []
                if causes is not None:
                    return Finding("fixable", known["fix"], causes, lock)
        return None

    def _lessons(self) -> list[dict]:
        """What helped against this error before. Fixes that we understand completely come first."""
        return sorted(self.memory.get(self.signature, []), key=lambda known: not known["causes"])

    def _still_first(self, causes: list[dict]) -> list[dict] | None:
        """A release that broke another set is only blamed for this one if it fails here as well."""
        checked, helpers = [], self.helpers
        for cause in causes:
            others = [f"{c['package']}=={c['last_good']}" for c in causes if c is not cause]
            said = self.error
            if others or helpers or self.lock.versions().get(cause["package"]) != cause["first_bad"]:
                pin = f"{cause['package']}=={cause['first_bad']}"
                self.helpers = [*helpers]
                passed = self._search(f"Try {pin}", [*others, pin])
                self.helpers = helpers  # what one release needs says nothing about the next step
                if passed or not self.last:
                    return None
                said = self.last
            checked.append({**cause, "error": signature(said)})
        return checked

    def _add_what_is_missing(self) -> Finding | None:
        """Some libraries use a package without asking for it. Often, adding what is missing is the whole fix."""
        package = _forgotten(self.error)
        if not package or package in self.lock.versions():
            return None
        lock = self._search(f"Add {package}", [package])
        fix = self.helpers = [package, *self.helpers]  # needed in any case, whatever else is wrong
        if lock:
            lock = self._attempt("Prove the fix in a fresh environment", fix, fresh=True)
        if not lock:
            return None
        self.memory.setdefault(self.signature, []).append({"fix": [*fix], "causes": []})
        return Finding("fixable", [*fix], [], lock)

    def _find_cause(self) -> Finding | None:
        self.base = self._go_back_in_time()
        return self._narrow_down(self.base) if self.base else None

    def _narrow_down(self, base: Lock) -> Finding | None:
        """From a set that works and one that fails to the few releases that make the difference."""
        suspects = self._suspects(base)
        if not suspects:
            return None
        order, ranks = self._rank(suspects)
        blamed = canonicalize_name(self.freed.split("==")[0])
        culprits = self._smallest(sorted(order, key=lambda s: s.name != blamed))
        if not culprits:
            return None
        for place, culprit in enumerate(culprits):
            culprits[place] = self._closer(culprit, self._others(culprit, culprits))
        culprits = list({culprit.name: culprit for culprit in culprits}.values())
        causes, bounds = [], []
        for culprit in list(culprits):
            others = self._others(culprit, culprits)
            said = self.error
            if len(culprits) > 1 or self.helpers:
                # Hold the other ones back and add what is missing, to see what this one does on its own.
                pin = f"{culprit.name}=={culprit.new}"
                if self._search(f"Try {pin}", [*others, pin]):
                    culprits.remove(culprit)
                    continue
                said = self.last
            good, bad, said = self._edge(culprit, others, said)
            bounds.append(f"{culprit.name}<{bad}")
            if said:
                causes.append(self._cause(culprit.name, good, bad, signature(said)))
        swapped = blamed in {c.name for c in culprits}
        for fix in (bounds, [f"{c.name}=={c.old}" for c in culprits]):
            fix, lock = self._prove(fix if swapped or not blamed else [self.freed, *fix])
            if lock:
                self.memory.setdefault(self.signature, []).append({"fix": fix, "causes": causes})
                if swapped:
                    return Finding("breaks", causes=causes)
                if ranks:
                    ranks = {
                        who: [names.index(c.name) + 1 for c in culprits if c.name in names]
                        for who, names in ranks.items()
                    }
                return Finding("fixable", [line for line in fix if line != self.freed], causes, lock, ranks=ranks)
        return None

    def _prove(self, fix: list[str]) -> tuple[list[str], Lock | None]:
        """Pass once more in a fresh environment, without the helpers if the fix can do without them."""
        helpers, self.helpers = self.helpers, []
        lock = self._attempt("Prove the fix in a fresh environment", fix, fresh=True)
        self.helpers = helpers
        if lock or not helpers:
            return fix, lock
        return [*helpers, *fix], self._attempt("Prove the fix in a fresh environment", fix, fresh=True)

    def _blame_a_pin(self) -> Finding | None:
        """Nothing around the two versions helps, so one of them is at fault, alone or together with others."""
        if len(self.pins) != 2:
            return None
        (uploaded, older), (_, newer) = sorted((self.releases.uploaded(*pin.split("==")), pin) for pin in self.pins)
        for freed, kept in ((newer, older), (older, newer)):
            self._free(freed, kept)
            if finding := self._try_last_good_releases():
                return finding
        # Most often the newer one changed something. Did the older one work with what there was in its own time?
        name, version = self._free(newer, older)
        base = self._that_day([older, name], uploaded, f"Go back to {uploaded[:10]}, when {older} came out")
        earlier = base and Version(base.versions()[canonicalize_name(name)]) < Version(version)
        if earlier and (finding := self._narrow_down(base)):
            return finding
        name, version = self._free(older, newer)
        base = self._search(f"Use the release before {older}", [f"{name}<{version}"])
        return self._narrow_down(base) if base else None

    def _free(self, freed: str, kept: str) -> list[str]:
        """From now on this pin may change, and only the other one has to stay."""
        self.freed, self.requirements = freed, [kept, *self.extras]
        return freed.split("==")

    def _try_last_good_releases(self) -> Finding | None:
        name, version = self.freed.split("==")
        for known in self._lessons():
            mine = [c for c in known["causes"] if c["package"] == canonicalize_name(name)]
            if not mine or Version(mine[0]["last_good"]) >= Version(version):
                continue
            before = [f"{c['package']}=={c['last_good']}" for c in known["causes"]]
            if self._search("Try the last good releases from before", before):
                causes = self._still_first(known["causes"])
                if causes:
                    return Finding("breaks", causes=[self._tight(cause, causes) for cause in causes])
        return None

    def _tight(self, cause: dict, causes: list[dict]) -> dict:
        """Releases that could not be installed in another set may well install in this one, so look at them again."""
        others = [f"{c['package']}=={c['last_good']}" for c in causes if c is not cause]
        gap = Suspect(cause["package"], cause["last_good"], cause["first_bad"])
        good, bad, said = self._edge(gap, others, {"type": "", "message": ""})
        if (good, bad) == (gap.old, gap.new) or not said:
            return cause
        error = signature(said) if bad != gap.new else cause["error"]
        return self._cause(gap.name, good, bad, error)

    def _cause(self, name: str, good: str, bad: str, error: str) -> dict:
        released = self.releases.uploaded(name, bad)[:10]
        return {"package": name, "last_good": good, "first_bad": bad, "released": released, "error": error}

    def _that_day(self, requirements: list[str], uploaded: str, what: str) -> Lock | None:
        """Everything as it was the day after, plus what old releases forgot to ask for."""
        for _ in range(3):
            try:
                era = self.lab.resolve([*requirements, *self.extras, *self.helpers], before=_day_after(uploaded))
                lock = era if self.freed else self.lab.resolve([*self.requirements, *self.helpers], prefer=era)
            except (Conflict, Untestable):
                self._note(what, "cannot be installed")
                return None
            if lock.id in self.tried:
                return None
            self.tried.add(lock.id)
            if self._run(what, lock):
                return lock
            helper = _forgotten(self.last) if self.last else ""
            if not helper or helper in self.helpers:
                return None
            self.helpers.append(helper)
        return None

    def _go_back_in_time(self) -> Lock | None:
        """Use the packages from the day each pinned version came out, wherever they still fit."""
        if not self.pins:
            return self._go_back_by_weeks()
        dated = []
        for pin in self.pins:
            name, version = pin.split("==")
            dated.append((self.releases.uploaded(name, version), pin))
        for uploaded, pin in sorted(dated):
            # Everything that existed by then, so packages needed by either library go back as well.
            existing = [other for when, other in dated if when[:10] <= uploaded[:10]]
            what = f"Use the other packages as they were on {uploaded[:10]}, when {pin} came out"
            if lock := self._that_day(existing, uploaded, what):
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
        pinned = {canonicalize_name(pin.split("==")[0]) for pin in self.pins if pin != self.freed}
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
            if size == len(order) and not self._old(pool):
                return []  # even all of them together do not help, so the difference is somewhere else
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

    def _others(self, culprit: Suspect, culprits: list[Suspect]) -> list[str]:
        """The pins that hold everything else that is at fault back."""
        pins = [f"{c.name}=={c.old}" for c in culprits if c is not culprit]
        swapped = canonicalize_name(self.freed.split("==")[0]) in {c.name for c in culprits}
        return [*pins, self.freed] if self.freed and not swapped else pins

    def _closer(self, culprit: Suspect, others: list[str]) -> Suspect:
        """Putting one package back can move another one along. If that one is enough, it is the real cause."""
        wanted = [*self.requirements, *self.helpers, *others]
        try:
            now = self.lab.resolve(wanted, prefer=self.lock).versions()
            back = self.lab.resolve([*wanted, f"{culprit.name}=={culprit.old}"], prefer=self.lock).versions()
        except (Conflict, Untestable):
            return culprit
        held = {canonicalize_name(line.split("==")[0]) for line in others} | {culprit.name}
        moved = [Suspect(n, back[n], now[n]) for n in back if n in now and n not in held and back[n] != now[n]]
        moved = [s for s in moved if Version(s.old) < Version(s.new)]
        by_name = {s.name: s for s in moved}
        for name in rank_by_rules(self.error, moved)[:4]:
            pin = f"{name}=={by_name[name].old}"
            lock = self._search(f"Put back only {name}, which moves along with {culprit.name}", [*others, pin])
            if lock and lock.versions().get(culprit.name) == now.get(culprit.name):
                return by_name[name]
        return culprit

    def _edge(self, culprit: Suspect, others: list[str], said: dict | None) -> tuple[str, str, dict | None]:
        """The last release that works, the first one that fails when it is run, and the error that one gives."""
        versions = self.releases.between(culprit.name, culprit.old, culprit.new)
        good, bad, refused = 0, len(versions) - 1, set()
        while between := [i for i in range(good + 1, bad) if i not in refused]:
            middle = between[len(between) // 2]
            pin = f"{culprit.name}=={versions[middle]}"
            if self._search(f"Try {pin}", [*others, pin]):
                good = middle
            elif self.last:
                bad, said = middle, self.last
            else:
                refused.add(middle)  # it cannot be installed with the others, so it did not break anything
                if len(refused) > 15:
                    return versions[good], versions[bad], None
        return versions[good], versions[bad], said

    # ------------------------------------------------------------ running things

    def _old(self, suspects: list[Suspect]) -> bool:
        names = ", ".join(s.name for s in suspects[:3]) + (
            f" and {len(suspects) - 3} more" if len(suspects) > 3 else ""
        )
        pins = [f"{s.name}=={s.old}" for s in suspects]
        if self.freed and canonicalize_name(self.freed.split("==")[0]) not in {s.name for s in suspects}:
            pins.append(self.freed)
        return bool(self._search(f"Put back the old {names}", pins))

    def _search(self, what: str, pins: list[str]) -> Lock | None:
        """Like _attempt, but a package that some library forgot to ask for does not end the search."""
        lock = self._attempt(what, pins)
        while not lock and self.last and (helper := _forgotten(self.last)) and helper not in self.helpers:
            self.helpers.append(helper)
            lock = self._attempt(f"{what}, and add {helper}", pins)
        return lock

    def _attempt(self, what: str, pins: list[str], *, fresh: bool = False) -> Lock | None:
        try:
            wanted = [*self.requirements, *self.helpers, *pins]
            lock = self.lab.resolve(wanted, prefer=None if fresh else self.lock)
        except (Conflict, Untestable):
            self.last = None
            self._note(what, "cannot be installed", pins)
            return None
        return lock if self._run(what, lock, pins, fresh=fresh) else None

    def _run(self, what: str, lock: Lock, pins: list[str] | None = None, *, fresh: bool = False) -> bool:
        if self.runs >= self.budget:
            self._note("Stop here", "test budget used up")
            raise OutOfBudget
        self.runs += 1
        self.last = None
        try:
            outcome = self.lab.run(lock, self.probe, fresh=fresh)
        except Untestable as problem:
            self._note(what, f"could not be tested: {problem}", pins)
            return False
        self.last = outcome.error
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
