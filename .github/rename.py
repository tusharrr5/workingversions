"""Give the project a new name and address everywhere at once.

    python3 .github/rename.py "New Name" https://newname.in
    python3 .github/rename.py "New Name" https://newname.in owner/new-repo     (if the repository is renamed too)

It only edits files. Look at the changes with `git diff`, then commit and push.
"""

import json
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
FILES = ["README.md", "action.yml", "pyproject.toml", "site/package.json", "docs/design.md"]


def rename(root: Path, name: str, address: str, repo: str = "") -> list[str]:
    where = root / "src/compatlab/brand.json"
    old = json.loads(where.read_text())
    parts = urlsplit(address if "://" in address else f"https://{address}")
    new = {
        **old,
        "name": name,
        "command": re.sub(r"[^a-z0-9]+", "", name.lower()),
        "origin": f"{parts.scheme}://{parts.netloc}",
        "base": parts.path.rstrip("/"),
        "repo": repo or old["repo"],
    }
    if not new["command"] or not parts.netloc:
        raise SystemExit("Give a name with letters in it and an address such as https://newname.in")
    # Addresses first, so that the short name inside them is not replaced on its own.
    swaps = [
        (old["origin"] + old["base"], new["origin"] + new["base"]),
        (old["repo"], "\0"),
        (old["name"], new["name"]),
        (old["command"], new["command"]),
        ("\0", new["repo"]),
    ]
    changed = []
    for file in [*FILES, *(str(p.relative_to(root)) for p in (root / ".github/ISSUE_TEMPLATE").glob("*.yml"))]:
        path = root / file
        if not path.exists():
            continue
        text = before = path.read_text()
        for was, now in swaps:
            text = text.replace(was, now)
        if text != before:
            path.write_text(text)
            changed.append(file)
    where.write_text(json.dumps(new, indent=2) + "\n")
    return [*changed, "src/compatlab/brand.json"]


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        raise SystemExit(__doc__)
    print("Changed:", ", ".join(rename(ROOT, *sys.argv[1:])))
    subprocess.run(["uv", "lock", "-q"], cwd=ROOT, check=False)
