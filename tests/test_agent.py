"""The repair agent, tested in a pretend PyPI where we know exactly what breaks."""

import itertools

import pytest
from packaging.requirements import Requirement
from packaging.version import Version

from compatlab.agent import Investigation, Suspect, judge, rank_by_rules
from compatlab.lab import Conflict, Lock, Outcome, Untestable
from compatlab.releases import Release

HISTORY = {
    "app": ["1.0:2024-01-10", "2.0:2024-06-10"],
    "tool": ["1.0:2024-01-05", "3.0:2024-09-01"],
    "hub": [f"0.{n}:2024-{m:02}-01" for n, m in zip(range(20, 31), range(1, 12), strict=True)],
    "net": ["0.27:2024-01-01", "0.28:2024-08-01", "0.29:2024-10-01"],
    "misc": ["1.0:2024-01-01", "1.1:2024-07-01"],
    "other": ["5.0:2024-01-01", "6.0:2024-07-01"],
    "six": ["1.17:2023-01-01"],
    "setuptools": ["80.0:2023-01-01"],
}


class FakeReleases:
    def of(self, name):
        return [Release(v, f"{d}T10:00:00Z") for v, d in (item.split(":") for item in HISTORY[name])]

    def uploaded(self, name, version):
        return next(r.uploaded for r in self.of(name) if r.version == version)

    def between(self, name, old, new):
        return [r.version for r in self.of(name) if Version(old) <= Version(r.version) <= Version(new)]


class FakeLab:
    """Installs the newest version of everything and fails when `breaks` says so."""

    def __init__(self, breaks, conflicts=lambda lock: False, needed_by=None):
        self.breaks, self.conflicts, self.runs, self.fresh_runs = breaks, conflicts, 0, 0
        self.needed_by = needed_by or {}  # {"hub": "tool"}: hub is only installed when tool is asked for

    def resolve(self, requirements, *, before=None, prefer=None):
        wanted = [Requirement(line) for line in requirements]
        chosen, options = {}, {}
        for name in HISTORY:
            if self.needed_by.get(name, wanted[0].name) not in {w.name for w in wanted}:
                continue
            fits = [
                r.version
                for r in FakeReleases().of(name)
                if (not before or r.uploaded < before)
                and all(Version(r.version) in w.specifier for w in wanted if w.name == name)
            ]
            if not fits:
                raise Conflict(f"no {name}")
            kept = prefer.versions().get(name) if prefer else None
            chosen[name] = kept if kept in fits else fits[-1]
            options[name] = fits[::-1]
        # Like a real installer: if packages refuse each other, try other versions of one or two of them.
        others = (
            {**chosen, **dict(zip(names, versions, strict=True))}
            for size in (0, 1, 2)
            for names in itertools.combinations(options, size)
            for versions in itertools.product(*(options[name] for name in names))
        )
        fitting = next((lock for lock in others if not self.conflicts(lock)), None)
        if fitting is None:
            raise Conflict("Because app needs another tool")
        return Lock(tuple(sorted(fitting.items())))

    def run(self, lock, probe, *, fresh=False):
        self.runs += 1
        self.fresh_runs += fresh
        message = self.breaks({name: Version(version) for name, version in lock.packages})
        if message == "untestable":
            raise Untestable("no network")
        return Outcome(True) if message is None else Outcome(False, "import", error(message))


def error(message, packages=("app",)):
    return {"type": "ImportError", "message": message, "final": f"ImportError: {message}",
            "packages": list(packages), "traceback": message}  # fmt: skip


HUB = "cannot import name 'x' from 'hub'"
HUB_CAUSE = {
    "package": "hub", "last_good": "0.25", "first_bad": "0.26", "released": "2024-07-01", "error": f"ImportError: {HUB}"
}  # fmt: skip


def hub_break(lock):
    return HUB if lock["hub"] >= Version("0.26") else None


def job(**changes):
    return {"pair": "app--tool", "a": "1.0", "b": "1.0", "pins": ["app==1.0", "tool==1.0"], "extras": [],
            "probe": "p", **changes}  # fmt: skip


def test_finds_the_exact_release_that_broke_it():
    result = judge(FakeLab(hub_break), FakeReleases(), job(), memory={})
    assert result["raw"] == "fixable"
    assert result["fix"] == ["hub<0.26"]
    assert result["causes"] == [HUB_CAUSE]
    assert "hub==0.25" in result["fixed_lock"]
    assert result["step"] == "import"


def test_goes_back_in_time_for_packages_that_either_library_brings():
    # app is the newer pin, and only tool brings hub. torch 2.2 with torchvision 0.17 and NumPy 2 looks like this.
    lab = FakeLab(hub_break, needed_by={"hub": "tool"})
    assert judge(lab, FakeReleases(), job(), memory={})["fix"] == ["hub<0.26"]


def test_adds_the_package_that_a_library_forgot_to_ask_for():
    lab = FakeLab(lambda lock: None if "six" in lock else "No module named 'six'", needed_by={"six": "six"})
    result = judge(lab, FakeReleases(), job(), memory={})
    assert (result["raw"], result["fix"], result["causes"]) == ("fixable", ["six"], [])
    assert lab.fresh_runs > 0


def test_adds_every_package_that_was_forgotten():
    def breaks(lock):
        return next((f"No module named '{name}'" for name in ("six", "setuptools") if name not in lock), None)

    lab = FakeLab(breaks, needed_by={"six": "six", "setuptools": "setuptools"})
    result = judge(lab, FakeReleases(), job(), memory={})
    assert (result["raw"], result["fix"], result["causes"]) == ("fixable", ["six", "setuptools"], [])


def test_a_release_is_not_blamed_for_a_package_that_was_forgotten():
    # Without six nothing works. With it, the release that really broke something shows its own error.
    lab = FakeLab(lambda lock: hub_break(lock) if "six" in lock else "No module named 'six'", needed_by={"six": "six"})
    result = judge(lab, FakeReleases(), job(), memory={})
    assert (result["fix"], result["causes"]) == (["six", "hub<0.26"], [HUB_CAUSE])


def test_never_installs_an_unknown_package_named_in_an_error():
    asked = []

    class Watched(FakeLab):
        def resolve(self, requirements, **options):
            asked.extend(requirements)
            return super().resolve(requirements, **options)

    result = judge(Watched(lambda lock: "No module named 'totally_new_thing'"), FakeReleases(), job(), memory={})
    assert result["raw"] == "breaks"
    assert not any("totally" in line for line in asked)


def test_names_the_release_when_one_of_the_two_versions_is_to_blame():
    # Like openai 1.40 with httpx 0.29: no extra pin can help, but we can still say which httpx started it.
    memory = {}
    lab = FakeLab(hub_break)
    result = judge(lab, FakeReleases(), job(b="0.30", pins=["app==1.0", "hub==0.30"]), memory=memory)
    assert (result["raw"], result["fix"]) == ("breaks", [])
    assert result["causes"] == [HUB_CAUSE]
    first, lab.runs = lab.runs, 0
    again = judge(lab, FakeReleases(), job(b="0.28", pins=["app==1.0", "hub==0.28"]), memory=memory)
    assert again["causes"] == [HUB_CAUSE] and lab.runs < first  # it learns, and still checks both sides of the edge


def test_names_every_release_when_the_newer_version_is_not_the_only_problem():
    # Like gradio 4 with huggingface-hub 2: going back only helps together with an older fastapi.
    def breaks(lock):
        return "localhost is not accessible" if lock["net"] >= Version("0.28") else hub_break(lock)

    memory = {}
    lab = FakeLab(breaks)
    result = judge(lab, FakeReleases(), job(b="0.30", pins=["app==1.0", "hub==0.30"]), memory=memory)
    assert (result["raw"], result["fix"]) == ("breaks", [])
    assert {c["package"]: (c["first_bad"], c["error"]) for c in result["causes"]} == {
        "hub": ("0.26", f"ImportError: {HUB}"),
        "net": ("0.28", "ImportError: localhost is not accessible"),
    }
    first, lab.runs = lab.runs, 0
    again = judge(lab, FakeReleases(), job(b="0.28", pins=["app==1.0", "hub==0.28"]), memory=memory)
    assert again["causes"] == result["causes"] and lab.runs < first


def test_a_release_that_only_refuses_to_install_is_not_called_the_cause():
    # Like diffusers 0.27 with a new transformers: that one insists on the huggingface-hub that broke diffusers.
    def refuses(chosen):
        return Version(chosen["net"]) >= Version("0.28") and Version(chosen["hub"]) < Version("0.26")

    lab = FakeLab(hub_break, refuses)
    result = judge(lab, FakeReleases(), job(b="0.29", pins=["app==1.0", "net==0.29"]), memory={})
    assert (result["raw"], result["fix"]) == ("breaks", [])
    assert [c["package"] for c in result["causes"]] == ["hub"]


@pytest.mark.parametrize(("needed_below", "fix"), [("0.26", ["setuptools", "hub<0.26"]), ("0.22", ["hub<0.26"])])
def test_adds_a_forgotten_package_while_going_back_in_time(needed_below, fix):
    # Old releases often need setuptools, which Python 3.12 no longer brings. Only say so if the fix needs it too.
    def breaks(lock):
        if lock["hub"] < Version(needed_below) and "setuptools" not in lock:
            return "No module named 'setuptools'"
        return hub_break(lock)

    lab = FakeLab(breaks, needed_by={"setuptools": "setuptools"})
    result = judge(lab, FakeReleases(), job(), memory={})
    assert (result["raw"], result["fix"]) == ("fixable", fix)


def test_no_release_is_named_when_nothing_helps():
    result = judge(FakeLab(lambda lock: "always broken"), FakeReleases(), job(), memory={})
    assert (result["raw"], result["causes"]) == ("breaks", [])


def test_the_fix_is_proven_in_a_fresh_environment():
    lab = FakeLab(hub_break)
    result = judge(lab, FakeReleases(), job(), memory={})
    assert lab.fresh_runs == 2  # the failure was repeated, and the fix was repeated
    assert result["trace"][-1] == {
        "action": "Prove the fix in a fresh environment", "result": "passes", "pins": ["hub<0.26"]
    }  # fmt: skip


def test_finds_two_causes_that_only_work_together():
    def breaks(lock):
        if lock["net"] >= Version("0.28"):
            return "unexpected keyword argument 'proxies'"
        return hub_break(lock)

    result = judge(FakeLab(breaks), FakeReleases(), job(), memory={})
    assert sorted(result["fix"]) == ["hub<0.26", "net<0.28"]
    # Both have to go back, but each one is only blamed for what it does itself.
    errors = {c["package"]: c["error"] for c in result["causes"]}
    assert errors == {"hub": f"ImportError: {HUB}", "net": "ImportError: unexpected keyword argument 'proxies'"}


def test_a_release_that_could_not_be_installed_did_not_break_anything():
    # Like accelerate 0.32 with NumPy 2: the installer refuses it, and only 1.0 fails when it is run.
    lab = FakeLab(hub_break, lambda chosen: chosen["hub"] in ("0.23", "0.24", "0.25"))
    result = judge(lab, FakeReleases(), job(), memory={})
    assert result["causes"] == [{**HUB_CAUSE, "last_good": "0.22"}]
    assert result["fix"] == ["hub<0.26"] and "hub==0.22" in result["fixed_lock"]


def test_the_first_release_that_fails_is_named_with_the_error_it_gives_itself():
    # Like huggingface-hub 1.0 with diffusers: it fails for want of six, and only later releases fail differently.
    def breaks(lock):
        return "something else" if Version("0.26") <= lock["hub"] < Version("0.28") else hub_break(lock)

    result = judge(FakeLab(breaks), FakeReleases(), job(), memory={})
    assert (result["error"]["message"], result["fix"]) == (HUB, ["hub<0.26"])
    assert result["causes"] == [{**HUB_CAUSE, "error": "ImportError: something else"}]


def test_blames_the_package_that_moved_along_and_not_the_one_that_was_put_back():
    # Like gradio with starlette 1.0: an older fastapi helps too, but only because it brings an older starlette.
    lab = FakeLab(
        lambda lock: "localhost is not accessible" if lock["other"] >= Version("6.0") else None,
        lambda chosen: chosen["misc"] == "1.0" and chosen["other"] == "6.0",
    )
    result = judge(lab, FakeReleases(), job(), memory={}, model=lambda error, suspects: ["misc"])
    assert (result["fix"], [c["package"] for c in result["causes"]]) == (["other<6.0"], ["other"])


def test_a_remembered_release_is_checked_again_before_it_is_blamed():
    # Newer versions of a library often cope with a release that broke the older ones.
    def breaks(lock):
        limit = "0.26" if lock["app"] < Version("2.0") else "0.28"
        return HUB if lock["hub"] >= Version(limit) else None

    memory = {}
    assert judge(FakeLab(breaks), FakeReleases(), job(), memory=memory)["causes"][0]["first_bad"] == "0.26"
    result = judge(FakeLab(breaks), FakeReleases(), job(a="2.0", pins=["app==2.0", "tool==1.0"]), memory=memory)
    assert (result["fix"], result["causes"][0]["first_bad"]) == (["hub<0.28"], "0.28")


@pytest.mark.parametrize("wrong_first", [["misc", "other", "net"], ["other"], ["net", "misc", "other", "hub"]])
def test_a_wrong_model_costs_time_but_not_truth(wrong_first):
    result = judge(FakeLab(hub_break), FakeReleases(), job(), memory={}, model=lambda e, s: wrong_first)
    assert result["fix"] == ["hub<0.26"]
    assert result["ranks"]["rules"] == [1]
    assert result["ranks"]["model"][0] > 1


def test_a_model_that_is_down_falls_back_to_rules():
    def model(error, suspects):
        raise ConnectionRefusedError

    assert judge(FakeLab(hub_break), FakeReleases(), job(), memory={}, model=model)["fix"] == ["hub<0.26"]


def test_remembers_a_fix_and_uses_it_next_time():
    memory, first, second = {}, FakeLab(hub_break), FakeLab(hub_break)
    judge(first, FakeReleases(), job(), memory=memory)
    result = judge(second, FakeReleases(), job(a="2.0", pins=["app==2.0", "tool==1.0"]), memory=memory)
    assert result["fix"] == ["hub<0.26"]
    assert result["causes"] == [HUB_CAUSE]
    assert second.runs == 4 < first.runs  # fail, fail again, remembered fix passes, the release still fails


def test_a_remembered_fix_without_a_cause_is_where_the_search_starts():
    # The fix helps, but nobody knows which release made it necessary. One night we could not prove that part.
    memory, lab = {f"ImportError: {HUB}": [{"fix": ["hub<0.25"], "causes": []}]}, FakeLab(hub_break)
    result = judge(lab, FakeReleases(), job(), memory=memory)
    assert (result["raw"], result["fix"], result["causes"]) == ("fixable", ["hub<0.26"], [HUB_CAUSE])
    lab.runs = 0
    again = judge(lab, FakeReleases(), job(a="2.0", pins=["app==2.0", "tool==1.0"]), memory=memory)
    assert again["causes"] == [HUB_CAUSE] and lab.runs == 4  # what we know completely is tried first


def test_a_remembered_fix_is_kept_when_there_is_no_time_to_find_its_cause():
    lab, releases = FakeLab(hub_break), FakeReleases()
    finding = Investigation(
        lab,
        releases,
        pins=["app==1.0", "tool==1.0"],
        extras=[],
        probe="p",
        lock=lab.resolve(["app==1.0", "tool==1.0"]),
        error=error(HUB),
        memory={f"ImportError: {HUB}": [{"fix": ["hub<0.25"], "causes": []}]},
        budget=2,
    ).solve()
    assert (finding.verdict, finding.fix, finding.causes) == ("fixable", ["hub<0.25"], [])


def test_adds_a_forgotten_package_in_the_middle_of_a_search():
    # Like diffusers 0.27 with huggingface-hub 1.0: something else used to bring six, and newer releases do not.
    def breaks(lock):
        if lock["hub"] < Version("0.26") and lock["misc"] >= Version("1.1") and "six" not in lock:
            return "No module named 'six'"
        return hub_break(lock)

    result = judge(FakeLab(breaks, needed_by={"six": "six"}), FakeReleases(), job(), memory={})
    assert (result["fix"], result["causes"]) == (["six", "hub<0.26"], [HUB_CAUSE])


def test_the_older_of_the_two_versions_can_be_the_one_that_broke():
    # Like trl 1.15 with a transformers that came out after it: trl 1.14 works with the same transformers.
    memory, lab = {}, FakeLab(hub_break)
    pins = ["hub==0.26", "net==0.29"]
    result = judge(lab, FakeReleases(), job(pins=pins), memory=memory)
    assert (result["raw"], result["fix"], result["causes"]) == ("breaks", [], [HUB_CAUSE])
    first, lab.runs = lab.runs, 0
    again = judge(lab, FakeReleases(), job(pins=["hub==0.27", "net==0.29"]), memory=memory)
    assert again["causes"] == [HUB_CAUSE] and lab.runs < first


def test_a_remembered_gap_is_searched_again():
    # Elsewhere, hub 0.24 and 0.25 could not be installed, so 0.26 looked like the first one that fails.
    said = f"ImportError: {HUB}"
    cause = {**HUB_CAUSE, "last_good": "0.23"}
    lab = FakeLab(lambda lock: HUB if lock["hub"] >= Version("0.25") else None)
    result = judge(lab, FakeReleases(), job(b="0.30", pins=["app==1.0", "hub==0.30"]),
                   memory={said: [{"fix": ["hub<0.26"], "causes": [cause]}]})  # fmt: skip
    [found] = result["causes"]
    assert (found["last_good"], found["first_bad"], found["released"]) == ("0.24", "0.25", "2024-06-01")


def test_gives_up_early_when_the_difference_is_not_in_the_versions():
    # The old set had a package that nothing asks for today. No version we could put back brings that one back.
    class Lost(FakeLab):
        def resolve(self, requirements, *, before=None, prefer=None):
            lock = super().resolve(requirements, before=before, prefer=prefer)
            return Lock((*lock.packages, ("legacy", "1.0"))) if before else lock

    lab = Lost(lambda lock: None if "legacy" in lock else HUB)
    result = judge(lab, FakeReleases(), job(b="0.30", pins=["app==1.0", "hub==0.30"]), memory={})
    assert (result["raw"], result["causes"]) == ("breaks", [])
    assert lab.runs < 15


def test_says_when_an_old_set_cannot_be_installed_any_more():
    lab = FakeLab(hub_break, lambda chosen: chosen["hub"] == "0.20")
    result = judge(lab, FakeReleases(), job(), memory={})
    assert [step["result"] for step in result["trace"]][:2] == ["cannot be installed", "cannot be installed"]


def test_says_breaks_when_no_pin_can_help():
    result = judge(FakeLab(lambda lock: "app and tool disagree"), FakeReleases(), job(), memory={})
    assert result["raw"] == "breaks"
    assert result["fix"] == []
    assert "fixed_lock" not in result


def test_out_of_budget_still_reports_the_working_set_it_found():
    lab, releases = FakeLab(hub_break), FakeReleases()
    lock = lab.resolve(["app==1.0", "tool==1.0"])
    finding = Investigation(
        lab,
        releases,
        pins=["app==1.0", "tool==1.0"],
        extras=[],
        probe="p",
        lock=lock,
        error=error("x"),
        budget=1,
    ).solve()
    assert (finding.verdict, finding.fix) == ("fixable", [])
    assert finding.lock.versions()["hub"] == "0.20"


def test_works_conflict_and_unknown():
    releases = FakeReleases()
    assert judge(FakeLab(lambda lock: None), releases, job(), memory={})["raw"] == "works"

    clash = FakeLab(lambda lock: None, lambda c: c["app"] == "1.0" and c["tool"] == "1.0")
    result = judge(clash, releases, job(), memory={})
    assert (result["raw"], result["reason"]) == ("conflict", "Because app needs another tool")

    impossible = judge(FakeLab(lambda lock: None), releases, job(pins=["app==9.9", "tool==1.0"]), memory={})
    assert impossible["raw"] == "unknown"
    assert judge(FakeLab(lambda lock: "untestable"), releases, job(), memory={})["raw"] == "unknown"


def test_a_failure_that_does_not_repeat_is_not_reported():
    answers = iter(["boom", None])
    result = judge(FakeLab(lambda lock: next(answers)), FakeReleases(), job(), memory={})
    assert result["raw"] == "unknown"


def test_skips_a_set_that_has_not_changed_since_last_time():
    lab = FakeLab(hub_break)
    lock = lab.resolve(["app==1.0", "tool==1.0"])
    assert judge(lab, FakeReleases(), job(last=lock.id), memory={})["raw"] == "same"
    assert lab.runs == 0


def test_rules_put_the_named_package_first():
    suspects = [Suspect("misc", "1.0", "1.1"), Suspect("other", "5.0", "6.0"), Suspect("hub", "0.20", "0.30")]
    assert rank_by_rules(error("cannot import name 'x' from 'hub'"), suspects)[0] == "hub"
    assert rank_by_rules(error("something else", ["misc"]), suspects)[0] == "misc"
    assert rank_by_rules(error("something else"), suspects)[0] == "other"
