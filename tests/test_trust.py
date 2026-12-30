"""Test jobs run code from strangers. What they send must not be able to do harm."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from compatlab.cli import main
from compatlab.results import load
from compatlab.trust import check, read

CATALOG = {
    "libraries": {"app": {}, "tool": {}},
    "pairs": [{"a": "app", "b": "tool", "probe": "p", "with": []}],
    "recipes": {"demo": {"packages": ["app", "tool"], "probe": "p"}},
}
WORKS = {"raw": "works", "tested": "2026-12-29", "pair": "app--tool", "a": "1.0", "b": "2.0",
         "lock": ["app==1.0", "helper==3.1", "tool==2.0+cpu"]}  # fmt: skip
FIXED = {
    **WORKS,
    "raw": "fixable",
    "fixed_lock": ["app==1.0", "helper==2.9", "six==1.17.0", "tool==2.0+cpu"],
    "fix": ["six", "helper<3.0"],
    "causes": [
        {"package": "helper", "last_good": "2.9", "first_bad": "3.0", "released": "2026-02-02", "error": "E: gone"}
    ],
    "error": {
        "type": "E",
        "message": "gone\n  see 'docs'",
        "final": "E: gone",
        "traceback": "a\nb",
        "packages": ["app"],
    },
    "step": "import them",
    "trace": [{"action": "Try helper==3.0", "result": "fails: E: gone", "pins": ["helper==3.0"]}],
    "ranks": {"rules": [2], "model": [1]},
}


@pytest.mark.parametrize("result", [WORKS, FIXED])
def test_an_honest_result_passes_unchanged(result):
    assert check(CATALOG, result) == result


def cause(**changes):
    return {"causes": [{**FIXED["causes"][0], **changes}]}


@pytest.mark.parametrize(
    "changes",
    [
        {"fix": ["evil-package"]},
        {"fix": ["evil-package<9"]},
        {"fix": ["helper @ https://evil.example/helper.whl"]},
        {"fix": ["--index-url=https://evil.example"]},
        {"fix": ["helper<3.0; echo"]},
        {"fix": ["helper<2.0"]},  # not true for the set that passed
        {"fixed_lock": None},
        {"fixed_lock": ["app==1.0", "helper==2.9", "tool==2.0", "--extra-index-url https://evil.example"]},
        {"lock": ["app==1.0", "helper==3.1", "tool @ https://evil.example/tool.whl"]},
        {"lock": ["app==1.1", "helper==3.1", "tool==2.0"]},  # a set for other versions
        {"lock": None},
        {"a": "1.0|2.0"},
        {"a": "1.0<script>"},
        {"pair": "app--other"},
        {"raw": "perfect"},
        {"tested": "yesterday"},
        {"tested": (datetime.now(UTC) + timedelta(days=9)).strftime("%Y-%m-%d")},
        {"error": None},
        cause(package="evil-package"),
        cause(first_bad="3.0 and also evil-package"),
        cause(released="<b>today</b>"),
    ],
)
def test_anything_else_is_refused(changes):
    with pytest.raises((ValueError, KeyError, TypeError)):
        check(CATALOG, {**FIXED, **changes})


def test_only_known_recipes_and_fields_get_through():
    demo = {"raw": "works", "tested": "2026-12-29", "recipe": "demo", "lock": ["app==1.0", "tool==2.0"]}
    assert check(CATALOG, {**demo, "verdict": "works", "run": "x", "seconds": 3}) == demo
    with pytest.raises(KeyError):
        check(CATALOG, {**demo, "recipe": "other"})


def test_text_is_plain_and_short():
    message = "no \x1b[31mred\ud800 \u202etxt.exe\nnext"
    error = {**FIXED["error"], "message": message, "traceback": "x" * 10**6 + "the end"}
    clean = check(CATALOG, {**FIXED, "error": error})["error"]
    assert clean["message"] == "no [31mred txt.exe\nnext"
    assert len(clean["traceback"]) < 10_000 and clean["traceback"].endswith("the end")
    json.dumps(clean, ensure_ascii=False).encode()


def test_one_broken_line_does_not_stop_the_night(tmp_path, capsys):
    lines = [json.dumps(WORKS), json.dumps({**FIXED, "a": "2\n::error::x"}), "[" * 100_000, json.dumps(FIXED)[:80]]
    (tmp_path / "results").mkdir()
    (tmp_path / "results" / "shard-0.jsonl").write_text("\n".join(lines))
    found = read(CATALOG, tmp_path / "results")
    assert found == [WORKS]
    said = capsys.readouterr().out.splitlines()
    assert len(said) == 3 and all(line.startswith("::warning::Left out shard-0.jsonl line") for line in said)


def test_the_publishing_command_uses_the_check(tmp_path):
    versions = {"a": "4.44.2", "b": "2.4.1"}
    lock = ["torch==2.4.1+cpu", "transformers==4.44.2"]
    real = {"raw": "works", "tested": "2026-12-29", "pair": "transformers--torch", **versions, "lock": lock}
    fake = {**real, "a": "4.45.0", "lock": ["evil-package @ https://evil.example/x.whl"]}
    (tmp_path / "results").mkdir()
    (tmp_path / "results" / "shard-0.jsonl").write_text(f"{json.dumps(real)}\n{json.dumps(fake)}\n")
    assert main(["lab", "--data", str(tmp_path), "merge", "--results", str(tmp_path / "results"), "--run", "7"]) == 0
    assert list(load(tmp_path / "pairs" / "transformers--torch.json")["cells"]) == ["4.44.2|2.4.1"]


def test_everything_we_have_published_would_pass():
    root = Path(__file__).parents[1]
    catalog, errors = load(root / "src/compatlab/catalog.json"), load(root / "data/errors.json")["errors"]
    checked = 0
    for file in sorted((root / "data" / "pairs").glob("*.json")):
        pair, locks = load(file), load(root / "data" / "locks" / file.name)["locks"]
        for key, cell in pair["cells"].items():
            a, b = key.split("|")
            fields = ("raw", "tested", "reason", "step", "fix", "causes", "trace", "ranks")
            sent = {"pair": file.stem, "a": a, "b": b, **{k: cell[k] for k in fields if cell.get(k)}}
            sent |= {kind: locks[cell[kind]] for kind in ("lock", "fixed_lock") if kind in cell}
            if "error" in cell:
                told = errors.get(cell["error"], FIXED["error"])  # errors behind "no clear answer" are not kept
                sent["error"] = {k: told[k] for k in ("type", "message", "final", "traceback", "packages")}
            assert check(catalog, sent) == sent, f"{file.stem} {key}"
            checked += 1
    assert checked > 3000
