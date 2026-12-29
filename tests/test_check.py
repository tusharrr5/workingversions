"""Reading versions and matching errors. site/test/match.test.ts runs the same cases on the website's code."""

import io
import json
from pathlib import Path

import pytest

from compatlab import check, cli

CASES = json.loads((Path(__file__).parent / "cases.json").read_text())
KNOWN = list(CASES["index"]["libraries"])


@pytest.mark.parametrize(("text", "expected"), CASES["versions"])
def test_reads_versions(text, expected):
    found = {name: version.split("+")[0] for name, version in check.read_versions(text, KNOWN).items()}
    assert found == expected


@pytest.mark.parametrize(("version", "tested", "expected"), CASES["closest"])
def test_closest_version(version, tested, expected):
    assert check.closest(version, tested) == expected


@pytest.mark.parametrize(("fix", "pins", "verdict"), CASES["settle"])
def test_a_pin_that_is_already_there(fix, pins, verdict):
    assert check.settle({"verdict": "fixable", "fix": fix}, pins)["verdict"] == verdict


@pytest.mark.parametrize(("text", "expected"), CASES["errors"])
def test_matches_errors(text, expected):
    assert [[e["slug"], e["exact"]] for e in check.find_errors(text, CASES["known"])] == expected


@pytest.fixture
def api(monkeypatch):
    cells = {
        "pairs/transformers--huggingface-hub.json": {
            "4.44.2|2.8.0": {"verdict": "breaks", "step": "import transformers"}
        },
        "pairs/transformers--torch.json": {"4.44.2|2.4.1": {"verdict": "works", "tested": "2026-12-30"}},
        "pairs/openai--httpx.json": {"1.40.1|0.29.0": {"verdict": "fixable", "fix": ["httpx<0.28"], "step": "import"}},
    }
    files = {name: {"cells": found} for name, found in cells.items()}
    files |= {"index.json": CASES["index"], "errors.json": {"errors": CASES["known"]}}
    monkeypatch.setattr(check, "fetch", files.__getitem__)


def run(monkeypatch, capsys, arguments, typed=""):
    monkeypatch.setattr("sys.stdin", io.StringIO(typed))
    code = cli.main(arguments)
    return code, capsys.readouterr().out


def test_check_puts_problems_first_and_fails_the_build(api, monkeypatch, capsys, tmp_path):
    file = tmp_path / "requirements.txt"
    file.write_text("transformers==4.44.2\nhuggingface-hub==2.8.0\ntorch==2.4.0\nopenai==1.40.0\nhttpx==0.29.0\n")
    code, out = run(monkeypatch, capsys, ["check", str(file)])
    assert code == 1
    assert [line.split()[0] for line in out.splitlines() if not line.startswith(" ")] == ["BREAKS", "PIN", "ok"]
    assert "add httpx<0.28" in out and "/pairs/transformers-huggingface-hub/#4.44.2+2.8.0" in out


def test_check_passes_quietly_when_all_is_well(api, monkeypatch, capsys):
    assert run(monkeypatch, capsys, ["check", "-"], "torch==2.4.1\ntransformers==4.44.2")[0] == 0
    code, out = run(monkeypatch, capsys, ["check", "-", "--json"], "torch==2.4.1\ntransformers==9.9")
    assert code == 0 and json.loads(out)["not_tested"] == [{"transformers": "9.9", "torch": "2.4.1"}]


def test_explain(api, monkeypatch, capsys):
    code, out = run(monkeypatch, capsys, ["explain", "-"], CASES["errors"][0][0])
    assert code == 0 and "Fix: pin httpx<0.28" in out
    assert "not seen this error" in run(monkeypatch, capsys, ["explain", "-"], "KeyError: 3")[1]
