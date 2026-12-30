"""Reading versions and matching errors. site/test/match.test.ts runs the same cases on the website's code."""

import io
import json
import time
import urllib.request
from pathlib import Path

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
    assert code == 0 and json.loads(out)["not_tested"] == [{"transformers": "9.9", "torch": "2.4.1"}]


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
