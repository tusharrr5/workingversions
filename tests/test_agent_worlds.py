"""The repair agent in hundreds of random pretend worlds. Whatever it claims has to be true in all of them."""

import itertools
import os
import random
from datetime import date, timedelta

import pytest
import test_agent
from packaging.version import Version
from test_agent import FakeLab, FakeReleases

from compatlab.agent import judge
from compatlab.lab import Conflict, Lock, signature

FREE = ("app", "tool", "hub", "net", "misc", "other")
FORGOTTEN = ("six", "setuptools")
WORLDS = int(os.environ.get("WORLDS", 300))


class World:
    def __init__(self, seed):
        self.rng = rng = random.Random(seed)
        self.history = {name: ["1.0:2020-01-01"] for name in FORGOTTEN}
        for name in FREE:
            days = sorted(rng.sample(range(1000), rng.randint(2, 9)))
            self.history[name] = [f"{n}.0:{date(2021, 1, 1) + timedelta(d)}" for n, d in enumerate(days, 1)]
        self.faults = [self.fault(number) for number in range(rng.randint(1, 4))]
        self.refusals = [self.span(upwards=u) + self.span(upwards=not u) for u in rng.choices([True, False], k=2)]
        self.refusals = self.refusals[: rng.choice([0, 0, 1, 2])]

    def span(self, upwards=None):
        """A package, and the versions of it that take part."""
        name = self.rng.choice(FREE)
        edge = self.rng.randint(1, len(self.history[name]))
        upwards = self.rng.random() < 0.8 if upwards is None else upwards
        end = self.rng.choice([99, 99, edge + 2]) if upwards else edge
        return ((name, edge if upwards else 0, end),)

    def fault(self, number):
        spans = self.span() if self.rng.random() < 0.7 else self.span() + self.span()
        missing = self.rng.choice([None, None, None, *FORGOTTEN])
        return spans, missing, f"No module named '{missing}'" if missing else f"fault {number}"

    @staticmethod
    def inside(lock, spans):
        return all(low <= Version(str(lock[name])).major < end for name, low, end in spans)

    def breaks(self, lock):
        for spans, missing, message in self.faults:
            if self.inside(lock, spans) and (not missing or missing not in lock):
                return message
        return None

    def refuses(self, chosen):
        return any(self.inside(chosen, spans) for spans in self.refusals)

    def lab(self):
        return FakeLab(self.breaks, self.refuses, needed_by={name: name for name in FORGOTTEN})

    def outcome(self, requirements, prefer):
        """None if it passes, the error if it fails and "refused" if it cannot be installed."""
        try:
            lock = self.lab().resolve(requirements, prefer=prefer)
        except Conflict:
            return "refused"
        message = self.breaks({name: Version(version) for name, version in lock.packages})
        return message and f"ImportError: {message}"

    def is_true(self, cause, result, pins):
        """In one and the same surroundings, the good release passes, the bad one fails with this error, and nothing
        between them can be installed. A visitor's own two versions only count as surroundings if they can stay."""
        failing = Lock.parse("\n".join(result["lock"]))
        name = cause["package"]
        highest = {c["package"]: c["last_good"] for c in result["causes"] if c is not cause}
        for pin in pins:
            if pin.split("==")[0] != name:
                highest.setdefault(*pin.split("=="))
        fixed = {pin.split("==")[0] for pin in pins} if result["raw"] == "fixable" else set()
        ranges = [
            [f"{other}=={n}.0" for n in range(Version(v).major, Version(v).major - 1 if other in fixed else 0, -1)]
            for other, v in highest.items()
        ]
        low, high = Version(cause["last_good"]).major, Version(cause["first_bad"]).major
        for helpers in ([], ["six"], ["setuptools"], [*FORGOTTEN]):
            for held in itertools.product(*ranges):
                tried = [self.outcome([*held, *helpers, f"{name}=={n}.0"], failing) for n in range(low, high + 1)]
                if tried[0] is None and tried[-1] == cause["error"] and set(tried[1:-1]) <= {"refused"}:
                    return True
        return False


@pytest.mark.parametrize("seed", range(WORLDS))
def test_every_claim_is_true(seed, monkeypatch):
    world = World(seed)
    monkeypatch.setattr(test_agent, "HISTORY", world.history)
    memory = {}
    for _ in range(5):
        names = world.rng.sample(FREE, 2)
        pins = [f"{name}=={world.rng.randint(1, len(world.history[name]))}.0" for name in names]
        job = {"pins": pins, "extras": [], "probe": "p"}
        model = world.rng.choice([None, lambda error, suspects: world.rng.sample([s.name for s in suspects], 1)])
        lab = world.lab()
        result = judge(lab, FakeReleases(), job, memory=memory, model=model)
        if result["raw"] in ("fixable", "breaks"):
            assert signature(result["error"]) == f"ImportError: {result['error']['message']}"
            for cause in result["causes"]:
                assert world.is_true(cause, result, pins), (seed, pins, result)
        if result.get("fix"):
            # What a visitor gets from our command is the set that passed.
            lock = lab.resolve([*pins, *result["fix"]])
            assert lock.text.split() == result["fixed_lock"], (seed, pins, result)
        if result["raw"] == "fixable":
            lock = Lock.parse("\n".join(result["fixed_lock"]))
            assert world.breaks({name: Version(version) for name, version in lock.packages}) is None
        for known in memory.values():  # some nights we could not prove which release was behind a fix
            for entry in known:
                if world.rng.random() < 0.2:
                    entry["causes"] = []
