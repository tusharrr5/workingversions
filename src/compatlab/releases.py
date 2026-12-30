"""What was released on PyPI, and when."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.utils import InvalidWheelFilename, canonicalize_name, parse_wheel_filename
from packaging.version import InvalidVersion, Version

PYTHON = "3.12"


def fetch(url: str, *, data: bytes | None = None, tries: int = 4) -> bytes:
    for attempt in range(tries):
        try:
            request = urllib.request.Request(url, data=data, headers={"User-Agent": "compatlab"})
            with urllib.request.urlopen(request, timeout=60) as reply:
                return reply.read()
        except urllib.error.HTTPError as problem:
            if problem.code < 500 and problem.code != 429:
                raise
            if attempt == tries - 1:
                raise
        except OSError:
            if attempt == tries - 1:
                raise
        time.sleep(2**attempt)
    raise AssertionError("unreachable")


@dataclass(frozen=True)
class Release:
    version: str
    uploaded: str  # 2024-10-17T09:12:00Z

    @property
    def date(self) -> str:
        return self.uploaded[:10]


class Releases:
    """Final releases that Python 3.12 on Linux can install, oldest version first."""

    def __init__(self, read=lambda name: json.loads(fetch(f"https://pypi.org/pypi/{name}/json"))):
        self._read = read
        self._files: dict[str, dict[str, list[dict]]] = {}
        self._known: dict[str, list[Release]] = {}
        self._guard = threading.Lock()

    def of(self, name: str) -> list[Release]:
        name = canonicalize_name(name)
        files = self.files(name)
        with self._guard:
            if name not in self._known:
                self._known[name] = _installable(files)
            return self._known[name]

    def files(self, name: str) -> dict[str, list[dict]]:
        """Everything that was uploaded, by version."""
        name = canonicalize_name(name)
        with self._guard:
            if name not in self._files:
                self._files[name] = self._read(name)["releases"]
            return self._files[name]

    def uploaded(self, name: str, version: str) -> str:
        wanted = Version(version.split("+")[0])
        return next(r.uploaded for r in self.of(name) if Version(r.version) == wanted)

    def between(self, name: str, old: str, new: str) -> list[str]:
        low, high = Version(old.split("+")[0]), Version(new.split("+")[0])
        return [r.version for r in self.of(name) if low <= Version(r.version) <= high]

    def newest_before(self, name: str, moment: str) -> str | None:
        past = [r.version for r in self.of(name) if r.uploaded < moment]
        return past[-1] if past else None


def _installable(files_by_version: dict) -> list[Release]:
    found = []
    for text, files in files_by_version.items():
        try:
            version = Version(text)
        except InvalidVersion:
            continue
        if version.is_prerelease:
            continue
        usable = [f for f in files if not f.get("yanked") and _fits(f)]
        if usable:
            found.append((version, Release(text, min(f["upload_time_iso_8601"] for f in usable))))
    return [release for _, release in sorted(found, key=lambda item: item[0])]


def _fits(file: dict) -> bool:
    if file.get("packagetype") != "bdist_wheel":
        return False
    try:
        if file.get("requires_python") and PYTHON not in SpecifierSet(file["requires_python"]):
            return False
        tags = parse_wheel_filename(file["filename"])[3]
    except (InvalidSpecifier, InvalidWheelFilename, InvalidVersion):
        return False
    return any(_fits_tag(tag.interpreter, tag.abi, tag.platform) for tag in tags)


def _fits_tag(interpreter: str, abi: str, platform: str) -> bool:
    if platform != "any" and not ("linux" in platform and platform.endswith("x86_64")):
        return False
    if interpreter in ("py3", "py312", "cp312"):
        return True
    return abi == "abi3" and interpreter.startswith("cp3") and int(interpreter[3:] or 0) <= 12
