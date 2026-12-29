"""One command must change the name and the address everywhere."""

import importlib.util
import json
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("rename", ROOT / ".github" / "rename.py")
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)


def test_no_old_name_is_left_behind(tmp_path):
    listed = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT, check=True, capture_output=True, text=True,
    ).stdout.splitlines()  # fmt: skip
    files = [f for f in listed if not f.startswith("data/") and not f.endswith(("uv.lock", "package-lock.json"))]
    for file in files:
        (tmp_path / file).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / file, tmp_path / file)
    old = json.loads((ROOT / "src/compatlab/brand.json").read_text())

    script.rename(tmp_path, "Zebra Pins", "https://zebrapins.in", "someone/zebra")

    new = json.loads((tmp_path / "src/compatlab/brand.json").read_text())
    assert (new["command"], new["origin"], new["base"]) == ("zebrapins", "https://zebrapins.in", "")
    readme = (tmp_path / "README.md").read_text()
    assert "uvx --from git+https://github.com/someone/zebra zebrapins check" in readme
    assert "(https://zebrapins.in/pairs/)" in readme
    left = [f for f in files if any(word in (tmp_path / f).read_text(errors="ignore").lower()
                                    for word in (old["command"], old["repo"].lower()))]  # fmt: skip
    assert left == []
