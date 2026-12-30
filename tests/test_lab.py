"""Locks, error signatures and the probe harness."""

import json
import subprocess
import sys

import pytest

from compatlab.lab import NO_WHEELS, PROBES, Lock, Untestable, explain_conflict, read_report, signature, slugify
from compatlab.releases import Releases, _fits_tag


def test_a_lock_is_the_same_whatever_the_order_or_spelling():
    one = Lock.parse("Torch==2.4.1+cpu\nhuggingface_hub==0.25.2\n# note\n")
    two = Lock.parse("huggingface-hub==0.25.2\ntorch==2.4.1+cpu")
    assert one == two and one.id == two.id
    assert one.versions() == {"huggingface-hub": "0.25.2", "torch": "2.4.1"}


def error(kind, message):
    return {"type": kind, "message": message, "final": "", "packages": [], "traceback": ""}


@pytest.mark.parametrize(
    ("kind", "message", "expected"),
    [
        (
            "ImportError",
            "cannot import name 'cached_download' from 'huggingface_hub' (huggingface_hub/__init__.py)",
            "ImportError: cannot import name 'cached_download' from 'huggingface_hub'",
        ),
        (
            "ImportError",
            "tokenizers>=0.19,<0.20 is required, but found tokenizers==0.21.4.\nTry: pip install",
            "ImportError: tokenizers>=<version>,<<version> is required, but found tokenizers==<version>",
        ),
        ("ValueError", "bad object at 0x7f3a", "ValueError: bad object at 0x0"),
        ("AssertionError", "", "AssertionError:"),
    ],
)
def test_signature_drops_what_changes_between_machines(kind, message, expected):
    assert signature(error(kind, message)).rstrip(".") == expected


def test_slug_is_short_and_readable():
    assert slugify("ImportError: cannot import name 'x' from 'hub'") == "importerror-cannot-import-name-x-from-hub"
    assert len(slugify("word " * 80)) <= 90


def test_conflict_reason_is_one_clean_line():
    text = "  × No solution found when resolving:\n  ╰─▶ Because a==1 depends on\n      b==2, we can conclude.\n\n  hint: Wheels are"
    assert explain_conflict(text) == "Because a==1 depends on b==2, we can conclude."


def harness(tmp_path, name):
    report = tmp_path / "report.json"
    done = subprocess.run([sys.executable, str(PROBES), name, str(report)], capture_output=True, text=True)
    return report, done.returncode, done.stderr


def test_harness_reports_a_pass_a_failure_and_a_crash(tmp_path):
    assert read_report(*harness(tmp_path, "selftest")).ok

    failed = read_report(*harness(tmp_path, "selftest:fail"))
    assert (failed.ok, failed.step, failed.error["type"]) == (False, "import", "ImportError")
    assert failed.error["message"] == "cannot import name 'old' from 'hub' (hub/__init__.py)"  # the first cause
    assert failed.error["final"] == "RuntimeError: Failed to import the model"
    assert "/tmp" not in json.dumps(failed.error)

    crashed = read_report(*harness(tmp_path, "selftest:crash"))
    assert (crashed.ok, crashed.step, crashed.error["message"]) == (False, "import", "Python stopped with SIGABRT")


def test_machine_problems_are_never_blamed_on_versions(tmp_path):
    report = tmp_path / "r.json"
    report.write_text(
        json.dumps({"ok": False, "step": "x", "error": error("OSError", "[Errno 28] No space left on device")})
    )
    with pytest.raises(Untestable):
        read_report(report, 1, "")
    with pytest.raises(Untestable):
        read_report(tmp_path / "missing.json", 1, "boom")


def test_releases_skip_what_cannot_be_installed():
    def file(version, tag="py3-none-any", **extra):
        name = f"hub-{version}-{tag}.whl"
        when = f"2024-01-{len(version):02}T00:00:00Z"
        return {"filename": name, "packagetype": "bdist_wheel", "upload_time_iso_8601": when, **extra}

    listing = {
        "1.10": [file("1.10")],
        "1.9": [file("1.9")],
        "2.0rc1": [file("2.0rc1")],
        "3.0": [file("3.0", yanked=True)],
        "4.0": [file("4.0", requires_python=">=3.13")],
        "5.0": [{"filename": "hub-5.0.tar.gz", "packagetype": "sdist", "upload_time_iso_8601": ""}],
        "6.0": [],
    }
    releases = Releases(lambda name: {"releases": listing})
    assert [r.version for r in releases.of("hub")] == ["1.9", "1.10"]
    assert releases.between("hub", "1.9", "1.10+cpu") == ["1.9", "1.10"]


@pytest.mark.parametrize(
    ("tag", "fits"),
    [
        (("cp312", "cp312", "manylinux_2_28_x86_64"), True),
        (("cp39", "abi3", "manylinux2014_x86_64"), True),
        (("cp313", "abi3", "manylinux2014_x86_64"), False),
        (("cp311", "cp311", "manylinux2014_x86_64"), False),
        (("cp312", "cp312", "macosx_11_0_arm64"), False),
    ],
)
def test_wheel_tags(tag, fits):
    assert _fits_tag(*tag) is fits


@pytest.mark.parametrize(
    ("said", "names"),
    [
        ("all versions of ffmpy have no usable wheels and gradio>=4.36.1 depends on ffmpy", ["ffmpy"]),
        ("Because pypika==0.48.9 has no usable wheels and only pypika==0.48.9 is available", ["pypika"]),
        ("Because app==1.0 depends on hub<1 and you require hub==2.0", []),
    ],
)
def test_names_packages_that_only_came_as_source_code(said, names):
    assert NO_WHEELS.findall(said) == names
