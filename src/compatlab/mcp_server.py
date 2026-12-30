"""MCP server, so coding agents can look up tested versions instead of recalling them."""

from __future__ import annotations

from typing import Any

from mcp.server import MCPServer

from . import check

server = MCPServer(
    check.BRAND["name"],
    instructions=(
        "Tested answers about which versions of Python AI libraries work together (PyTorch, Transformers, PEFT, TRL, "
        "Diffusers, LangChain, OpenAI and more). Use it before you write or change version numbers for these libraries, "
        "and when an import or a call fails after an install."
    ),
)


@server.tool()
def check_versions(versions: str) -> dict[str, Any]:
    """Check whether these library versions work together, from real installs that were run.

    versions: lines such as "transformers==4.44.2", or a whole requirements file or pip freeze output.
    A verdict of "fixable" means the set works after adding the pins in "fix".
    """
    return check.check(versions, check.fetch)


@server.tool()
def explain_error(error: str) -> dict[str, Any]:
    """Find the cause and a proven fix for a Python error that comes from mismatched AI library versions.

    error: the error message or the full traceback. Installed versions can be added on extra lines.
    When pip or uv finds "no matching distribution", "not_found" says which Python versions and systems a release has
    files for.
    """
    return check.explain(error, check.fetch)


@server.tool()
def compatible_versions(library: str, version: str, other: str) -> dict[str, Any]:
    """List the versions of `other` that work with one version of `library`, newest first.

    Example: library="torch", version="2.4.1", other="transformers". If we did not test exactly that version, the
    answer comes from the same minor release. "needs" is what the library itself asks for, and always holds.
    """
    index = check.fetch("index.json")
    library, other = check.normal(library), check.normal(other)
    pair = next((p for p in index["pairs"] if {p["a"], p["b"]} == {library, other}), None)
    if pair is None:
        partners = sorted({p["b"] if p["a"] == library else p["a"] for p in index["pairs"] if library in p.values()})
        return {"error": f"{library} and {other} are not tested together", "tested_with": partners}
    file = check.fetch(f"pairs/{pair['a']}--{pair['b']}.json")
    cells, needs = file["cells"], file.get("needs", {})
    ours, theirs = (check.tested_versions(cells, place) for place in ((0, 1) if pair["a"] == library else (1, 0)))
    rule = needs.get(library, {}).get(version.split("+")[0])
    asks = {"needs": f"{other}{rule}"} if rule else {}
    tested = check.closest(version, ours)
    if not tested:
        return {"error": f"{library} {version} is not tested with {other}", "tested_versions": ours, **asks}
    answer = {"library": library, "version": tested[0], "other": other, **asks,
              "works": [], "works_with_pins": {}, "avoid": []}  # fmt: skip
    for candidate in theirs:
        versions = {library: version, other: candidate}
        found = check.look_up(cells, {name: versions[name] for name in (pair["a"], pair["b"])}, needs)
        cell = cells[found["key"]] if "key" in found else found.get("refused")
        if cell and cell["verdict"] == "works":
            answer["works"].append(candidate)
        elif cell and cell["verdict"] == "fixable" and cell.get("fix"):
            answer["works_with_pins"][candidate] = cell["fix"]
        elif cell and cell["verdict"] in ("breaks", "conflict"):
            answer["avoid"].append(candidate)
    return answer


@server.tool()
def working_sets() -> list[dict[str, Any]]:
    """Sets of current versions that pass tests today, for fine-tuning, RAG, search, image generation and agents."""
    sets = check.fetch("recipes.json")["recipes"]
    return [{key: one[key] for key in ("title", "tested", "install")} for one in sets if one["install"]]
