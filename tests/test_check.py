"""Reading versions and matching errors. site/test/match.test.ts runs the same cases on the website's code."""

import io
import json
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest
import truststore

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


@pytest.mark.parametrize(("cells", "a", "b", "expected"), CASES["find"])
def test_finds_the_set_that_answers(cells, a, b, expected):
    assert check.find(dict.fromkeys(cells, {}), a, b) == expected


@pytest.mark.parametrize(("text", "expected"), CASES["loose"])
def test_names_without_an_exact_version(text, expected):
    found = check.loose_names(text, KNOWN, check.read_versions(text, KNOWN))
    assert sorted(found) == sorted(expected)


@pytest.mark.parametrize(("fix", "pins", "verdict"), CASES["settle"])
def test_a_pin_that_is_already_there(fix, pins, verdict):
    assert check.settle({"verdict": "fixable", "fix": fix}, pins)["verdict"] == verdict


@pytest.mark.parametrize(("fix", "expected"), CASES["remedy"])
def test_says_what_to_do(fix, expected):
    assert check.remedy(fix) == expected


@pytest.mark.parametrize(("text", "expected"), CASES["errors"])
def test_matches_errors(text, expected):
    assert [[e["slug"], e["exact"]] for e in check.find_errors(text, CASES["known"])] == expected


@pytest.fixture
def api(monkeypatch):
    cells = {
        "pairs/transformers--huggingface-hub.json": {
            "4.44.2|2.8.0": {"verdict": "breaks", "step": "import transformers", "near": {"huggingface-hub": "0.25.2"}}
        },
        "pairs/transformers--torch.json": {"4.44.2|2.4.1": {"verdict": "works", "tested": "2026-12-30"}},
        "pairs/openai--httpx.json": {"1.40.1|0.29.0": {"verdict": "fixable", "fix": ["httpx<0.28"], "step": "import"}},
    }
    files = {name: {"cells": found} for name, found in cells.items()}
    files["pairs/transformers--torch.json"]["needs"] = {"transformers": {"4.44.1": "<2", "4.44.2": ">=2"}, "torch": {}}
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
    assert "works: huggingface-hub 0.25.2 with transformers 4.44.2" in out
    assert "add httpx<0.28" in out and "/pairs/transformers-huggingface-hub/#4.44.2+2.8.0" in out


def test_check_passes_quietly_when_all_is_well(api, monkeypatch, capsys):
    assert run(monkeypatch, capsys, ["check", "-"], "torch==2.4.1\ntransformers==4.44.2")[0] == 0
    code, out = run(monkeypatch, capsys, ["check", "-", "--json"], "torch==2.4.1\ntransformers==9.9")
    assert code == 0
    assert json.loads(out)["not_tested"] == [{"asked": {"transformers": "9.9", "torch": "2.4.1"}, "around": None}]


@pytest.mark.parametrize(("about", "cells", "a", "b", "expected"), CASES["around"])
def test_neighbours_of_an_untested_set(about, cells, a, b, expected):
    assert check.around(cells, {"x": a, "y": b}) == expected, about


@pytest.mark.parametrize(("version", "rule", "expected"), CASES["allows"])
def test_reads_the_rules_of_a_package(version, rule, expected):
    assert check.allows(version, rule) is expected


@pytest.mark.parametrize(("about", "cells", "needs", "asked", "expected"), CASES["lookup"])
def test_looks_up_two_versions(about, cells, needs, asked, expected):
    assert check.look_up(cells, asked, needs) == expected, about


def test_a_set_that_a_package_forbids_is_a_problem_without_a_test(monkeypatch, capsys, tmp_path):
    rule = "torchvision 0.19.1 needs torch==2.4.1."
    pair = {"cells": {"2.4.1|0.19.1": {"verdict": "works", "tested": "2026-12-29"}},
            "needs": {"torch": {"2.4.0": "", "2.4.1": ""}, "torchvision": {"0.19.1": "==2.4.1"}}}  # fmt: skip
    files = {"index.json": {"libraries": {"torch": [], "torchvision": []}, "pairs": [{"a": "torch", "b": "torchvision"}]},
             "pairs/torch--torchvision.json": pair}  # fmt: skip
    monkeypatch.setattr(check, "fetch", files.__getitem__)
    file = tmp_path / "requirements.txt"
    file.write_text("torch==2.4.0\ntorchvision==0.19.1\n")
    code, out = run(monkeypatch, capsys, ["check", str(file)])
    assert code == 1 and out.splitlines()[:3] == [
        "REFUSED torch 2.4.0 with torchvision 0.19.1: the installer will not accept this set",
        f"        {rule}",
        "        works: torch 2.4.1 with torchvision 0.19.1",
    ]


@pytest.mark.parametrize(
    ("verdict", "fix", "first", "second"),
    [
        ("works", [], "not tested, probably works", "every set we tested around it works: "),
        ("fixable", ["httpx<0.28"], "probably fine after you pin httpx<0.28", "every set we tested around it needs that: "),
        ("breaks", [], "not tested, probably fails", "every set we tested around it fails: "),
        ("unknown", [], "not tested yet", "the sets we tested around it disagree: "),
    ],
)  # fmt: skip
def test_tells_what_the_neighbours_say(verdict, fix, first, second):
    near = {"verdict": verdict, "fix": fix, "from": ["2.24.0", "0.28.1"], "to": ["2.54.0", "0.28.1"]}
    missing = {"asked": {"openai": "2.26.0", "httpx": "0.28.1"}, "around": near}
    lines = check.write_out({"results": [], "not_tested": [missing], "versions": {}}).splitlines()
    assert lines[0].startswith("?       openai 2.26.0 with httpx 0.28.1: ") and lines[0].endswith(first)
    assert lines[1] == f"        {second}openai 2.24.0 to 2.54.0 with httpx 0.28.1"
    near["from"] = near["to"]
    lines = check.write_out({"results": [], "not_tested": [missing], "versions": {}}).splitlines()
    if verdict != "unknown":
        assert (
            lines[1]
            == f"        {second.replace('every set we tested around it', 'the closest set we tested')}openai 2.54.0 with httpx 0.28.1"
        )


def test_a_list_with_ranges_is_checked_with_what_uv_picks_today(api, monkeypatch, capsys, tmp_path):
    file = tmp_path / "requirements.txt"
    file.write_text("transformers>=4.44\ntorch\n")
    monkeypatch.setattr(cli, "chosen_today", lambda file: "transformers==4.44.2\ntorch==2.4.1\nnumpy==2.6.0\n")
    code, out = run(monkeypatch, capsys, ["check", str(file)])
    assert code == 0 and out.startswith("ok      transformers 4.44.2 with torch 2.4.1\n")
    assert "uv picks them today: transformers 4.44.2, torch 2.4.1" in out and "not checked" not in out
    monkeypatch.setattr(cli, "chosen_today", lambda file: "")
    assert "transformers, torch: no exact version" in run(monkeypatch, capsys, ["check", str(file)])[1]


def test_uv_never_builds_a_package_for_a_check(monkeypatch):
    asked = []
    monkeypatch.setattr(cli.shutil, "which", lambda name: "/bin/uv")
    monkeypatch.setattr(
        cli.subprocess, "run", lambda command, **_: asked.append(command) or SimpleNamespace(returncode=1)
    )
    assert cli.chosen_today("requirements.txt") == ""
    assert asked[0][:3] == ["/bin/uv", "pip", "compile"] and asked[0][-3:] == [
        "--only-binary",
        ":all:",
        "requirements.txt",
    ]


def test_a_long_empty_text_is_read_quickly():
    text = "\n" * 50_000 + "torch==2.4.1\ntransformers>=4\n" + " " * 50_000
    started = time.monotonic()
    pins = check.read_versions(text, KNOWN)
    assert (pins, check.loose_names(text, KNOWN, pins)) == ({"torch": "2.4.1"}, ["transformers"])
    assert time.monotonic() - started < 5


def test_check_says_when_a_list_has_no_exact_versions(api, monkeypatch, capsys):
    code, out = run(monkeypatch, capsys, ["check", "-"], "transformers>=4.44\ntorch\nopenai==1.40.1\nhttpx==0.27.0\n")
    assert code == 0 and "?       transformers, torch: no exact version in this list, so not checked" in out


def test_reads_files_written_by_windows(api, monkeypatch, capsys, tmp_path):
    file = tmp_path / "requirements.txt"
    for encoding in ("utf-16", "utf-8-sig"):  # what PowerShell 5 and Notepad write
        file.write_bytes("transformers==4.44.2\r\ntorch==2.4.1\r\n".encode(encoding))
        code, out = run(monkeypatch, capsys, ["check", str(file)])
        assert (code, out) == (0, "ok      transformers 4.44.2 with torch 2.4.1\n")


def test_explain(api, monkeypatch, capsys):
    code, out = run(monkeypatch, capsys, ["explain", "-"], CASES["errors"][0][0])
    assert code == 0 and "Fix: pin httpx<0.28" in out
    assert "not seen this error" in run(monkeypatch, capsys, ["explain", "-"], "KeyError: 3")[1]


def test_mcp_tools(api):
    anyio = pytest.importorskip("anyio")
    client = pytest.importorskip("mcp").Client
    from compatlab.mcp_server import server

    async def talk():
        async with client(server) as agent:
            names = {tool.name for tool in (await agent.list_tools()).tools}
            assert names == {"check_versions", "explain_error", "compatible_versions", "working_sets"}
            found = await agent.call_tool("check_versions", {"versions": "openai==1.40.1\nhttpx==0.29.0"})
            assert found.structured_content["results"][0]["fix"] == ["httpx<0.28"]
            fits = await agent.call_tool(
                "compatible_versions", {"library": "httpx", "version": "0.29", "other": "OpenAI"}
            )
            assert fits.structured_content["works_with_pins"] == {"1.40.1": ["httpx<0.28"]}
            # 0.27.2 is a version we know, but only from another pair.
            none = await agent.call_tool(
                "compatible_versions", {"library": "httpx", "version": "0.27.2", "other": "openai"}
            )
            assert none.structured_content["tested_versions"] == ["0.29.0"]
            assert "needs" not in none.structured_content
            # The package itself says no, so the test of its neighbour 4.44.2 does not count for 4.44.1.
            question = {"library": "transformers", "version": "4.44.1", "other": "torch"}
            rules = (await agent.call_tool("compatible_versions", question)).structured_content
            assert rules["needs"] == "torch<2" and rules["avoid"] == ["2.4.1"] and rules["works"] == []

    anyio.run(talk)


def test_uses_the_certificates_of_the_operating_system(monkeypatch):
    # Python from python.org on a Mac brings no certificates, and company networks add their own.
    used = {}

    def urlopen(request, timeout, context):
        used["context"] = context
        return io.BytesIO(b"{}")

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    check.fetch.cache_clear()
    assert check.fetch("index.json") == {}
    check.fetch.cache_clear()
    assert isinstance(used["context"], truststore.SSLContext)
