"""Command line."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import urllib.error
from pathlib import Path

HERE = Path(__file__).parent
BRAND = json.loads((HERE / "brand.json").read_text())


def lab_commands(argv: list[str]) -> int:
    """Used by the nightly job. Needs uv."""
    from . import needs, pythons, results, trust
    from .releases import Releases

    parser = argparse.ArgumentParser(prog=f"{BRAND['command']} lab")
    parser.add_argument("--data", type=Path, default=Path("data"))
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("refresh", help="update the list of versions to test and what each release asks for")
    make = commands.add_parser("plan", help="choose what to test")
    make.add_argument("--budget", type=int, default=500)
    make.add_argument("--shards", type=int, default=14)
    make.add_argument("--only", default="")
    make.add_argument("--out", type=Path, default=Path("plan.json"))
    run = commands.add_parser("run", help="test one part of the plan")
    run.add_argument("--plan", type=Path, default=Path("plan.json"))
    run.add_argument("--shard", type=int, default=0)
    run.add_argument("--out", type=Path, default=Path("results"))
    run.add_argument("--minutes", type=float, default=70)
    run.add_argument("--workers", type=int, default=3)
    merge = commands.add_parser("merge", help="publish results into the data folder")
    merge.add_argument("--results", type=Path, default=Path("results"))
    merge.add_argument("--run", default="")
    request = commands.add_parser("request", help="turn an issue (in BODY) into a plan")
    request.add_argument("--recent", type=int, default=0)
    answer = commands.add_parser("answer", help="write the reply to a request")
    answer.add_argument("--plan", type=Path, default=Path("plan.json"))
    options = parser.parse_args(argv)
    catalog = json.loads((HERE / "catalog.json").read_text())

    if options.command == "refresh":
        releases = Releases()
        results.refresh(catalog, options.data, releases)
        print(f"Read what {needs.refresh(catalog, options.data, releases)} new releases ask for", file=sys.stderr)
        needs.ask_all(catalog, options.data)
        pythons.refresh(catalog, options.data, releases)
        pythons.newest(catalog, options.data)
    elif options.command == "plan":
        versions = json.loads((options.data / "versions.json").read_text())
        shards = results.plan(
            catalog, versions, options.data, budget=options.budget, shards=options.shards, only=options.only
        )
        options.out.write_text(json.dumps(shards))
        print(json.dumps(list(range(len(shards)))))
    elif options.command == "run":
        jobs = json.loads(options.plan.read_text())[options.shard]
        done = results.run_jobs(
            jobs, options.out / f"shard-{options.shard}.jsonl", data=options.data, minutes=options.minutes,
            workers=options.workers, model_url=os.environ.get("MODEL_URL", ""),
        )  # fmt: skip
        print(f"Tested {done} of {len(jobs)} sets")
    elif options.command == "merge":
        found = trust.read(catalog, options.results)
        results.merge(catalog, options.data, found, options.run)
        print(f"Published {len(found)} results")
    elif options.command == "request":
        job, note = results.read_request(catalog, Releases(), os.environ.get("BODY", ""), options.recent)
        Path("plan.json").write_text(json.dumps([[job]] if job else []))
        Path("note.md").write_text(note)
        print("true" if job else "false")
    elif options.command == "answer":
        from . import check

        [[job]] = json.loads(options.plan.read_text())
        a, b = job["pair"].split("--")
        key = f"{job['a']}|{job['b']}"
        cell = json.loads((options.data / "pairs" / f"{job['pair']}.json").read_text())["cells"].get(key)
        if cell is None:
            print("The test did not finish, so there is no answer yet. It will be tried again.")
            return 1
        url = f"{check.SITE}/pairs/{a}-{b}/#{job['a']}+{job['b']}"
        known = json.loads((options.data / "errors.json").read_text())["errors"].get(cell.get("error"), {})
        causes = [{**c, "started": c["error"] == known.get("signature")} for c in cell.get("causes") or []]
        reason = cell.get("why") or cell.get("reason")
        result = {**cell, "causes": causes, "reason": reason, "asked": {a: job["a"], b: job["b"]}, "url": url}
        print("```\n" + check.write_out({"results": [result], "not_tested": []}) + "\n```")
        print(f"[See the full result]({url}). The page updates a few minutes after this comment.")
    return 0


def installed() -> str:
    """Versions in the environment this was called from."""
    for command in (["uv", "pip", "freeze"], ["python3", "-m", "pip", "freeze"]):
        if shutil.which(command[0]):
            done = subprocess.run(command, capture_output=True, text=True)
            if done.returncode == 0 and done.stdout.strip():
                return done.stdout
    return ""


def chosen_today(file: str) -> tuple[str, str]:
    """The exact versions an install would pick today, and for which computer if it is not this one.

    Nothing is built or installed, so no package code runs.
    """
    if not (uv := shutil.which("uv")):
        return "", ""
    options = ["--quiet", "--no-header", "--no-annotate", "--only-binary", ":all:"]
    tests = ["--python-version", "3.12", "--python-platform", "x86_64-manylinux_2_28"]
    for where, more in (("", []), ("on Linux with Python 3.12", tests)):  # this Python can be too new for the list
        try:
            done = subprocess.run(
                [uv, "pip", "compile", *options, *more, file], capture_output=True, text=True, timeout=90
            )
        except subprocess.TimeoutExpired:
            break
        if done.returncode == 0:
            return done.stdout, where
    return "", ""


def decode(raw: bytes) -> str:
    """Windows PowerShell writes `pip freeze > requirements.txt` as UTF-16."""
    wide = raw.startswith((b"\xff\xfe", b"\xfe\xff"))
    return raw.decode("utf-16" if wide else "utf-8-sig", errors="replace")


def user_commands(argv: list[str]) -> int:
    from . import check

    parser = argparse.ArgumentParser(
        prog=BRAND["command"], description="Check AI library versions against real test runs."
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="check | explain | mcp")
    for name, about in (
        ("check", "check a requirements file, a lock file, or what is installed here"),
        ("explain", "find the cause and the fix for an error"),
    ):
        command = commands.add_parser(name, help=about, description=about)
        command.add_argument("file", nargs="?", help="a file, or - to read what you paste or pipe in")
        command.add_argument("--json", action="store_true", help="print the full answer as JSON")
    commands.add_parser("mcp", help="answer a coding agent that speaks MCP")
    options = parser.parse_args(argv)

    if options.command == "mcp":
        try:
            from .mcp_server import server
        except ImportError:
            extra = f"{BRAND['command']}[mcp] @ git+https://github.com/{BRAND['repo']}"
            parser.error(f'this needs one more package. Run: uvx --from "{extra}" {BRAND["command"]} mcp')
        server.run()
        return 0

    if options.file and options.file != "-":
        try:
            text = decode(Path(options.file).read_bytes())
        except OSError as problem:
            parser.error(f"cannot read {options.file}: {problem.strerror}")
    elif options.command == "check" and not options.file:
        text = installed()
    else:
        text = sys.stdin.read()
    try:
        report = getattr(check, options.command)(text, check.fetch)
        loose = report.get("no_exact_version")
        chosen, where = chosen_today(options.file) if loose and options.file not in (None, "-") else ("", "")
        if chosen:
            report = check.check(chosen, check.fetch)
            versions = report["versions"]
            report["chosen_today"] = {name: versions[name] for name in loose if name in versions}
            report["chosen_for"] = where
    except (urllib.error.URLError, TimeoutError) as problem:
        print(f"Could not reach {check.SITE}: {getattr(problem, 'reason', problem)}", file=sys.stderr)
        return 3
    if options.json:
        print(json.dumps(report, indent=2))
    elif options.command == "explain" and not (report["errors"] or report["results"] or report["not_found"]):
        print(f"We have not seen this error in our tests. Known errors: {check.SITE}/errors/")
    else:
        print(check.write_out(report))
    bad = any(result["verdict"] in ("breaks", "conflict", "fixable") for result in report["results"])
    return int(options.command == "check" and (bad or bool(report["not_found"])))


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    return lab_commands(argv[1:]) if argv[:1] == ["lab"] else user_commands(argv)


if __name__ == "__main__":
    sys.exit(main())
