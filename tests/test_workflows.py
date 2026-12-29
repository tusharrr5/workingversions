"""A workflow that does not parse is ignored by GitHub without a word, so check them here."""

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[1]
FILES = sorted([*(ROOT / ".github").rglob("*.yml"), ROOT / "action.yml"])


@pytest.mark.parametrize("file", FILES, ids=lambda file: file.name)
def test_the_file_is_valid_yaml(file):
    parsed = yaml.safe_load(file.read_text())
    if file.parent.name == "workflows":
        # YAML reads the key `on` as True.
        assert parsed["jobs"] and parsed[True]
