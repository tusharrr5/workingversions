"""Two runs can finish at the same moment. Neither may lose the other's results."""

import json
import os
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / ".github" / "publish.sh"

# Stands in for `uv run ... lab merge`: adds this run's result to the data it finds.
FAKE_UV = """#!/usr/bin/env python3
import json, os, pathlib, subprocess
data = pathlib.Path("data/errors.json")
known = json.loads(data.read_text())
known[os.environ["GITHUB_RUN_ID"]] = "tested"
data.write_text(json.dumps(known))
race = pathlib.Path(os.environ["RACE"])
if race.exists():
    race.unlink()
    subprocess.run(["bash", "-c", os.environ["OTHER_RUN"]], check=True)
"""


def git(folder, *args):
    done = subprocess.run(["git", "-C", folder, *args], check=True, capture_output=True, text=True)
    return done.stdout


def test_a_run_that_finishes_second_keeps_both_results(tmp_path):
    origin, ours, theirs = (tmp_path / name for name in ("origin.git", "ours", "theirs"))
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", origin], check=True)
    for clone in (ours, theirs):
        subprocess.run(["git", "clone", "-q", origin, clone], check=True, capture_output=True)
        git(clone, "config", "user.name", "test")
        git(clone, "config", "user.email", "test@example.com")
    (theirs / "data").mkdir()
    (theirs / "data" / "errors.json").write_text("{}")
    git(theirs, "checkout", "-q", "-B", "main")
    git(theirs, "add", ".")
    git(theirs, "commit", "-q", "-m", "start")
    git(theirs, "push", "-q", "origin", "main")
    git(ours, "pull", "-q", "origin", "main")

    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "uv").write_text(FAKE_UV)
    (tools / "uv").chmod(0o755)
    race = tmp_path / "race"
    race.touch()
    other = (
        f"cd '{theirs}' && echo '{{\"other\": \"tested\"}}' > data/errors.json && git commit -qam other && git push -q"
    )
    env = os.environ | {
        "PATH": f"{tools}:{os.environ['PATH']}",
        "GITHUB_RUN_ID": "7",
        "RACE": str(race),
        "OTHER_RUN": other,
        "PAUSE": "0",
    }
    done = subprocess.run(["bash", SCRIPT, "data: run 7"], cwd=ours, env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    published = json.loads(git(origin, "show", "main:data/errors.json"))
    assert published == {"other": "tested", "7": "tested"}


def test_nothing_new_is_not_a_failure(tmp_path):
    origin, ours = tmp_path / "origin.git", tmp_path / "ours"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", origin], check=True)
    subprocess.run(["git", "clone", "-q", origin, ours], check=True, capture_output=True)
    (ours / "data").mkdir()
    (ours / "data" / "errors.json").write_text('{"7": "tested"}')
    git(ours, "checkout", "-q", "-B", "main")
    git(ours, "add", ".")
    git(ours, "-c", "user.name=test", "-c", "user.email=test@example.com", "commit", "-q", "-m", "start")
    git(ours, "push", "-q", "origin", "main")
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "uv").write_text(FAKE_UV)
    (tools / "uv").chmod(0o755)
    env = os.environ | {"PATH": f"{tools}:{os.environ['PATH']}", "GITHUB_RUN_ID": "7", "RACE": "/nonexistent"}
    done = subprocess.run(["bash", SCRIPT, "data: run 7"], cwd=ours, env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert git(origin, "log", "--format=%s", "main").split() == ["start"]
