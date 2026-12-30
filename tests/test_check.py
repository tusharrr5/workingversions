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
    files["pythons/torch.json"] = {"releases": PYTHONS}
    files["asks.json"] = {"asks": {}}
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


@pytest.mark.parametrize(("text", "expected"), CASES["not_found"])
def test_reads_what_an_installer_could_not_find(text, expected):
    assert check.not_found(text) == expected


@pytest.mark.parametrize(("about", "releases", "rule", "listed", "expected"), CASES["python_help"])
def test_explains_which_python_fits(about, releases, rule, listed, expected):
    assert check.python_help(releases, rule, listed) == expected, about


@pytest.mark.parametrize(("python", "expected"), CASES["python_lines"])
def test_lists_the_systems_of_a_release(python, expected):
    assert check.python_lines(python) == expected


@pytest.mark.parametrize(("library", "rule", "expected"), CASES["own_index"])
def test_knows_where_the_builds_of_pytorch_are(library, rule, expected):
    assert check.own_index(library, rule) == expected


@pytest.mark.parametrize(("spans", "expected"), CASES["spans"])
def test_writes_python_versions_in_words(spans, expected):
    assert check.in_words(spans) == expected


@pytest.mark.parametrize(("rules", "expected"), CASES["clash"])
def test_knows_when_no_version_fits_two_rules(rules, expected):
    assert check.clash(*rules) is expected and check.clash(*reversed(rules)) is expected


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
    chosen = "transformers==4.44.2\ntorch==2.4.1\nnumpy==2.6.0\n"
    monkeypatch.setattr(cli, "chosen_today", lambda file: (chosen, ""))
    code, out = run(monkeypatch, capsys, ["check", str(file)])
    assert code == 0 and out.startswith("ok      transformers 4.44.2 with torch 2.4.1\n")
    assert "uv picks them today: transformers 4.44.2, torch 2.4.1" in out and "not checked" not in out
    monkeypatch.setattr(cli, "chosen_today", lambda file: (chosen, "on Linux with Python 3.12"))
    assert "uv picks them today on Linux with Python 3.12: transf" in run(monkeypatch, capsys, ["check", str(file)])[1]
    monkeypatch.setattr(cli, "chosen_today", lambda file: ("", ""))
    assert "transformers, torch: no exact version" in run(monkeypatch, capsys, ["check", str(file)])[1]


def test_uv_never_builds_a_package_for_a_check(monkeypatch):
    asked = []
    monkeypatch.setattr(cli.shutil, "which", lambda name: "/bin/uv")
    monkeypatch.setattr(
        cli.subprocess, "run", lambda command, **_: asked.append(command) or SimpleNamespace(returncode=1)
    )
    assert cli.chosen_today("requirements.txt") == ("", "")
    # First for this computer, and then for the one that we test on: a new Python has no files for an old release.
    assert len(asked) == 2 and "3.12" not in asked[0] and "3.12" in asked[1]
    for command in asked:
        assert command[:3] == ["/bin/uv", "pip", "compile"] and command[-1] == "requirements.txt"
        assert command[command.index("--only-binary") + 1] == ":all:"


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


PYTHONS = {
    "1.13.1": {"linux": "3.8-3.11", "mac-intel": "3.8-3.11"}, "2.4.1": {"linux": "3.8-3.12"}, "2.6.0": {"linux": "3.9-3.13"},
}  # fmt: skip


@pytest.mark.parametrize(
    ("asked", "listed", "says"),
    [
        ("torch==2.4.1", "2.6.0", [
            "NO FILE torch==2.4.1: nothing fits this Python or this computer", "torch 2.4.1 has files for:",
            "Python 3.8 to 3.12: Linux", "Macs with an Intel chip: the last one was torch 1.13.1 (Python 3.8 to 3.11)",
            "your error shows Python 3.13, which can take torch 2.6.0", "to get torch 2.4.1: uv venv --python 3.12"]),
        ("torch==2.5.0", "2.6.0", ["NO FILE torch==2.5.0: there is no such release on PyPI", "the closest: 2.4.1 and 2.6.0"]),
        ("torch==2.4.1+cu121", "2.6.0", ["PyTorch keeps them on its own server: --extra-index-url https://download.pytorch.org/whl/cu121"]),
        ("pytorch", "none", ["NO FILE pytorch: ", "the package is called torch, not pytorch", "torch 2.6.0 has files for:"]),
        ("some-package==1.0", "none", ["NO FILE some-package==1.0", "errors/no-matching-distribution/"]),
    ],
)  # fmt: skip
def test_says_why_an_installer_finds_nothing(monkeypatch, capsys, api, asked, listed, says):
    text = (f"ERROR: Could not find a version that satisfies the requirement {asked} (from versions: {listed})\n"
            f"ERROR: No matching distribution found for {asked}\n")  # fmt: skip
    for command in ("explain", "check"):
        code, out = run(monkeypatch, capsys, [command, "-"], text)
        assert code == int(command == "check") and all(line in out for line in says), out
        assert "not seen this error" not in out and "No tested pair" not in out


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


@pytest.mark.parametrize(("versions", "reason"), CASES["apart"]["sets"])
def test_knows_when_two_libraries_without_a_test_cannot_meet(versions, reason):
    assert check.apart(CASES["apart"]["asks"], versions) == reason


def test_a_list_can_clash_between_two_libraries_that_nobody_tests_together():
    files = {
        "index.json": {"libraries": {"langgraph": [], "langchain": [], "torch": []}, "pairs": []},
        "asks.json": {"asks": CASES["apart"]["asks"]},
    }
    report = check.check("langchain==1.7.1\nlanggraph==1.0.10\ntorch==2.4.1", files.__getitem__)
    [result] = report["results"]
    assert (result["verdict"], result["asked"]) == ("conflict", {"langgraph": "1.0.10", "langchain": "1.7.1"})
    written = check.write_out(report)
    assert "REFUSED langgraph 1.0.10 with langchain 1.7.1" in written
    assert "langchain 1.7.1 needs langgraph>=1.3.2,<1.4.0." in written
    # One library of ours has nothing to clash with, so nothing more is loaded.
    del files["asks.json"]
    assert check.check("torch==2.4.1\nflask==3.0", files.__getitem__)["results"] == []
