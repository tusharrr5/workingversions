"""What each release asks for, read from PyPI."""

import json

import pytest

from compatlab import needs
from compatlab.releases import Release
from compatlab.results import save


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        (["torch==2.4.1", "numpy", "pillow!=8.3.*,>=5.3.0"], "==2.4.1"),
        (["torch (==2.4.1)"], "==2.4.1"),
        (["Torch<3,!=2.1.0,>=1.13"], ">=1.13,!=2.1.0,<3"),
        (["torch~=2.4.1"], ">=2.4.1,<2.5"),
        (["torch~=2.4"], ">=2.4,<3"),
        (["torch==2.4.*"], ">=2.4,<2.5"),
        (["torch"], ""),
        (["numpy>=1.17"], ""),
        ([], ""),
        (['torch>=2.0; extra == "torch"'], ""),
        (['torch<2; python_version < "3.12"', 'torch>=2.2; python_version >= "3.12"'], ">=2.2"),
        (['torch==2.4.1; sys_platform == "darwin"'], ""),
        (["torch>=2.0", "torch<2.5"], ">=2.0,<2.5"),
        (["torch==0.8.1rc2"], None),
        (["torch!=2.4.*"], None),
        (["torch===weird"], None),
        (["numpy===weird", "torch>=2"], ">=2"),
        (["torch >= not a version"], None),
    ],
)
def test_reads_what_a_release_says_about_one_library(lines, expected):
    assert needs.rule("torch", lines) == expected


class Shelf:
    def __init__(self, **known):
        self.known = known

    def of(self, name):
        return [Release(version, "2026-01-01") for version in self.known[name]]


CATALOG = {"pairs": [{"a": "x", "b": "y"}, {"a": "x", "b": "z"}]}


def test_reads_every_release_once_and_only_new_ones_the_next_time(tmp_path):
    asked = []

    def read(name, version):
        asked.append((name, version))
        return {("x", "1.0"): ["y>=2", "z"], ("x", "1.10"): ["y>=3"]}.get((name, version), [])

    shelf = Shelf(x=["1.0"], y=["2.0"], z=["5.0"])
    assert needs.refresh(CATALOG, tmp_path, shelf, read) == 3 and sorted(asked) == [
        ("x", "1.0"),
        ("y", "2.0"),
        ("z", "5.0"),
    ]
    assert json.loads((tmp_path / "needs" / "x--y.json").read_text()) == {"x": {"1.0": ">=2"}, "y": {"2.0": ""}}
    assert json.loads((tmp_path / "needs" / "x--z.json").read_text()) == {"x": {"1.0": ""}, "z": {"5.0": ""}}
    asked.clear()
    shelf.known["x"] = ["1.0", "1.9", "1.10"]
    assert needs.refresh(CATALOG, tmp_path, shelf, read) == 2 and sorted(asked) == [("x", "1.10"), ("x", "1.9")]
    text = (tmp_path / "needs" / "x--y.json").read_text()
    assert json.loads(text)["x"] == {"1.0": ">=2", "1.9": "", "1.10": ">=3"}
    assert text.index('"1.9"') < text.index('"1.10"')


def test_keeps_what_both_ask_from_a_third_package(tmp_path):
    asks = {
        "x": ["pydantic>=1,<2", "numpy>=1.20"],
        "y": ["pydantic<3,>=2", "x"],
        "z": ["numpy; extra == 'more'"],
    }
    shelf = Shelf(x=["1.0"], y=["2.0"], z=["5.0"])
    needs.refresh(CATALOG, tmp_path, shelf, lambda name, version: asks[name])
    published = json.loads((tmp_path / "needs" / "x--y.json").read_text())
    assert published["through"] == {"pydantic": {"x": {"1.0": ">=1,<2"}, "y": {"2.0": ">=2,<3"}}}
    assert "through" not in json.loads((tmp_path / "needs" / "x--z.json").read_text())
    shelf.known["y"] = ["2.0", "2.1"]
    asks["y"] = ["pydantic"]
    assert needs.refresh(CATALOG, tmp_path, shelf, lambda name, version: asks[name]) == 1
    published = json.loads((tmp_path / "needs" / "x--y.json").read_text())
    assert published["y"] == {"2.0": "", "2.1": ""} and published["through"]["pydantic"]["y"] == {"2.0": ">=2,<3"}


def test_what_could_not_be_read_stays_unknown(tmp_path):
    shelf = Shelf(x=["1.0", "1.1"], y=["2.0"], z=["5.0"])
    needs.refresh(CATALOG, tmp_path, shelf, lambda name, version: None if version == "1.0" else ["y==1.0rc1"])
    published = json.loads((tmp_path / "needs" / "x--y.json").read_text())
    assert published == {"x": {}, "y": {"2.0": ""}}


def test_writes_all_that_a_tested_release_asks_for(tmp_path):
    catalog = {"libraries": {"x": {}, "y": {}}, "pairs": [{"a": "x", "b": "y"}]}
    save(tmp_path / "pairs" / "x--y.json", {"cells": {"1.9|3.0": {}}})
    save(tmp_path / "versions.json", {"libraries": {"x": {"versions": [{"version": "1.9"}, {"version": "1.10"}]}}})
    asked = []

    def read(name, version):
        asked.append((name, version))
        lines = {"1.9": ["Y>=3,<4", "z==1.*", "extra-one>2; extra == 'all'", "odd===1.0"], "3.0": []}
        return lines.get(version)

    assert needs.ask_all(catalog, tmp_path, read) == 3
    rules = json.loads((tmp_path / "asks.json").read_text())
    assert rules == {"x": {"1.9": {"y": ">=3,<4", "z": ">=1,<2"}}, "y": {"3.0": {}}}
    # Only the one that could not be read is asked for again.
    asked.clear()
    assert needs.ask_all(catalog, tmp_path, read) == 1
    assert asked == [("x", "1.10")]
