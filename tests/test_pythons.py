"""Which Python versions and systems a release has files for."""

import json
import subprocess

import pytest

from compatlab import pythons, results


def wheel(tag, python=None, **more):
    return {"packagetype": "bdist_wheel", "filename": f"x-1.0-{tag}.whl", "requires_python": python, **more}


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ([wheel("py3-none-any", ">=3.9")], dict.fromkeys(pythons.SYSTEMS, "3.9-3.15")),
        ([wheel("py3-none-any", ">=3.8.1,<4.0")], dict.fromkeys(pythons.SYSTEMS, "3.8-3.15")),
        ([wheel("py3-none-any", ">=3.8,<3.13,!=3.10.*")], dict.fromkeys(pythons.SYSTEMS, "3.8-3.9 3.11-3.12")),
        ([wheel("cp312-cp312-manylinux1_x86_64")], {"linux": "3.12"}),
        ([wheel("cp312-cp312-manylinux_2_28_aarch64")], {"linux-arm": "3.12"}),
        ([wheel("cp39-abi3-win_amd64")], {"windows": "3.9-3.15"}),
        ([wheel("cp312-none-macosx_11_0_arm64")], {"mac": "3.12"}),
        ([wheel("cp311-cp311-macosx_10_9_universal2")], {"mac": "3.11", "mac-intel": "3.11"}),
        ([wheel("cp313-cp313t-manylinux_2_28_x86_64")], {}),  # a Python without its lock is another Python
        ([wheel("cp312-cp312-musllinux_1_2_x86_64")], {}),
        ([wheel("cp312-cp312-win32")], {}),
        ([wheel("py3-none-any", yanked=True)], {}),
        ([{"packagetype": "sdist", "filename": "x-1.0.tar.gz", "requires_python": None}], {}),
        ([wheel("not a wheel"), wheel("cp310-cp310-win_amd64", "nonsense")], {}),
    ],
)
def test_reads_the_files_of_a_release(files, expected):
    assert pythons.support(files) == expected


def test_writes_every_final_release(tmp_path):
    class Shelf:
        def files(self, name):
            return {"1.10": [wheel("cp312-cp312-win_amd64")], "1.9": [wheel("py3-none-any", ">=3.14")], "2.0rc1": [wheel("py3-none-any")],
                    "0.1": [{"packagetype": "sdist", "filename": "x-0.1.tar.gz"}], "0.2": [wheel("py3-none-any", yanked=True)], "odd": []}  # fmt: skip

    pythons.refresh({"libraries": {"x": {}}}, tmp_path, Shelf())
    releases = json.loads((tmp_path / "pythons" / "x.json").read_text())["releases"]
    assert releases == {"0.1": {}, "1.9": dict.fromkeys(pythons.SYSTEMS, "3.14-3.15"), "1.10": {"windows": "3.12"}}
    assert list(releases) == ["0.1", "1.9", "1.10"]


def test_asks_uv_about_the_newest_release(tmp_path):
    catalog, asked = {"libraries": {"x": {}, "y": {}}}, []
    results.save(tmp_path / "pythons" / "x.json", {"releases": {"1.9": {}, "1.10": {}}})
    results.save(tmp_path / "pythons" / "y.json", {"releases": {"3.0": {}}})

    def ask(name, version, minor, system):
        asked.append((name, version))
        return None if lost and name == "y" else minor >= 12 and (system, minor) != ("windows", 15)

    lost = False
    pythons.newest(catalog, tmp_path, ask)
    assert set(asked) == {("x", "1.10"), ("y", "3.0")}
    published = json.loads((tmp_path / "newest.json").read_text())
    assert published["x"] == {"version": "1.10", "linux": "3.12-3.15", "windows": "3.12-3.14", "mac": "3.12-3.15"}
    # Without a connection the last answer stays.
    lost = True
    results.save(tmp_path / "pythons" / "y.json", {"releases": {"3.0": {}, "3.1": {}}})
    pythons.newest(catalog, tmp_path, ask)
    assert json.loads((tmp_path / "newest.json").read_text()) == published


@pytest.mark.parametrize(
    ("code", "error", "expected"),
    [
        (0, "", True),
        (1, "  × No solution found when resolving dependencies:", False),
        (2, "error: Failed to fetch: `https://pypi.org/simple/x/`", None),
    ],
)
def test_a_lost_connection_is_no_answer(monkeypatch, code, error, expected):
    done = subprocess.CompletedProcess([], code, "", error)
    monkeypatch.setattr(pythons.subprocess, "run", lambda command, **options: done)
    assert pythons.installs("x", "1.0", 12, "mac") is expected
