"""Command line."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).parent
BRAND = json.loads((HERE / "brand.json").read_text())


def lab_commands(argv: list[str]) -> int:
    """Used by the nightly job. Needs uv."""
    from . import results
    from .releases import Releases

    parser = argparse.ArgumentParser(prog=f"{BRAND['command']} lab")
    parser.add_argument("--data", type=Path, default=Path("data"))
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("refresh", help="update the list of versions to test")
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
    options = parser.parse_args(argv)
    catalog = json.loads((HERE / "catalog.json").read_text())

    if options.command == "refresh":
        results.refresh(catalog, options.data, Releases())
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
        found = [
            json.loads(line)
            for file in sorted(options.results.rglob("*.jsonl"))
            for line in file.read_text().splitlines()
        ]
        results.merge(catalog, options.data, found, options.run)
        print(f"Published {len(found)} results")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["lab"]:
        return lab_commands(argv[1:])
    print(f"usage: {BRAND['command']} lab ...", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
