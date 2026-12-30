"""Install a set of versions in a clean environment and run a real test on it."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from packaging.utils import canonicalize_name

from .releases import PYTHON, Releases

PROBES = Path(__file__).with_name("probes.py")
PROBE_TIMEOUT = 300
TORCH = ("torch", "torchvision", "torchaudio")
PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;]+)")

NO_WHEELS = re.compile(r"(?:all versions of )?([a-z0-9][a-z0-9-]*)(?:[=<>!]\S*)? ha(?:s|ve) no usable wheels")

# Problems with the machine or the network. They say nothing about versions.
NOT_A_VERSION_PROBLEM = re.compile(
    r"No space left|name resolution|Connection ?(Error|refused|reset)|Max retries exceeded|OfflineMode"
    r"|LocalEntryNotFound|couldn't connect to|timed out|Cannot allocate memory|address already in use",
    re.IGNORECASE,
)

# The tested code gets this and nothing else: no tokens, no caches, no downloads.
QUIET = {
    "HF_HUB_OFFLINE": "1",
    "TRANSFORMERS_OFFLINE": "1",
    "HF_DATASETS_OFFLINE": "1",
    "HF_HUB_DISABLE_TELEMETRY": "1",
    "GRADIO_ANALYTICS_ENABLED": "False",
    "ANONYMIZED_TELEMETRY": "False",
    "LANGSMITH_TRACING": "false",
    "TOKENIZERS_PARALLELISM": "false",
    "OMP_NUM_THREADS": "1",
    "PYTHONDONTWRITEBYTECODE": "1",
    "PYTHONWARNINGS": "ignore",
    "NO_PROXY": "127.0.0.1,localhost",
}


class Conflict(Exception):
    """The installer refuses this set of versions."""


class Untestable(Exception):
    """We could not test this set fairly, so we make no claim about it."""


@dataclass(frozen=True)
class Lock:
    """An exact set of versions."""

    packages: tuple[tuple[str, str], ...]

    @classmethod
    def parse(cls, text: str) -> Lock:
        found = (PIN.match(line.strip()) for line in text.splitlines())
        return cls(tuple(sorted((canonicalize_name(m[1]), m[2]) for m in found if m)))

    @property
    def text(self) -> str:
        return "".join(f"{name}=={version}\n" for name, version in self.packages)

    @property
    def id(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()[:12]

    def versions(self) -> dict[str, str]:
        """Versions as PyPI shows them, without local parts such as +cpu."""
        return {name: version.split("+")[0] for name, version in self.packages}


@dataclass(frozen=True)
class Outcome:
    ok: bool
    step: str | None = None
    error: dict | None = None


class Lab:
    def __init__(self, releases: Releases, workdir: str | None = None):
        self.releases = releases
        self.workdir = workdir
        self.runs = 0
        self._tested: dict[tuple[str, str], Outcome] = {}
        self._guard = threading.Lock()

    def resolve(self, requirements: list[str], *, before: str | None = None, prefer: Lock | None = None) -> Lock:
        """Choose exact versions the way an installer would today, or would have before a given moment."""
        command = [
            "uv", "pip", "compile", "-", "--quiet", "--no-header", "--no-annotate",
            "--python-version", PYTHON, "--torch-backend", "cpu", "--only-binary", ":all:",
        ]  # fmt: skip
        lines, late = list(requirements), set(TORCH)
        if before:
            command += ["--exclude-newer", before]
            lines += self._torch_ceilings(requirements, before)
        while True:
            dates = [f"--exclude-newer-package={name}=2099-01-01T00:00:00Z" for name in sorted(late)] if before else []
            with tempfile.TemporaryDirectory(dir=self.workdir) as folder:
                output = Path(folder, "lock.txt")
                if prefer:  # uv keeps versions it finds in the output file when they still fit
                    output.write_text(prefer.text)
                done = subprocess.run(
                    [*command, *dates, "-o", str(output)],
                    input="\n".join(lines),
                    capture_output=True,
                    text=True,
                    timeout=300,
                )
                if done.returncode == 0:
                    return Lock.parse(output.read_text())
            # Some packages only came as source code back then, which we never run. Take a newer build of those.
            source_only = set(NO_WHEELS.findall(re.sub(r"\s+", " ", done.stderr))) - late
            if not before or not source_only:
                break
            late |= source_only
        if "No solution found" in done.stderr:
            raise Conflict(explain_conflict(done.stderr))
        raise Untestable(f"The installer stopped: {done.stderr.strip()[-300:]}")

    def _torch_ceilings(self, requirements: list[str], before: str) -> list[str]:
        """PyTorch's own index lists builds later than PyPI does, so hold its packages back by PyPI's dates."""
        pinned = {m[1] for m in map(PIN.match, requirements) if m}
        ceilings = []
        for name in TORCH:
            if name not in pinned and (newest := self.releases.newest_before(name, before)):
                ceilings.append(f"{name}<={newest}" if name in requirements or name == "torch" else "")
        return [line for line in ceilings if line]

    def run(self, lock: Lock, probe: str, *, fresh: bool = False) -> Outcome:
        """Test a set in a new environment. `fresh` repeats a test we already have an answer for."""
        key = (lock.id, probe)
        if not fresh and key in self._tested:
            return self._tested[key]
        outcome = self._run(lock, probe)
        with self._guard:
            self.runs += 1
            self._tested[key] = outcome
        return outcome

    def _run(self, lock: Lock, probe: str) -> Outcome:
        with tempfile.TemporaryDirectory(dir=self.workdir, prefix="env-") as folder:
            env, home = Path(folder, "env"), Path(folder, "home")
            home.mkdir()
            listing = Path(folder, "lock.txt")
            listing.write_text(lock.text)
            python = env / "bin" / "python"
            for command in (
                ["uv", "venv", "--quiet", "--python", PYTHON, str(env)],
                ["uv", "pip", "install", "--quiet", "--no-deps", "--python", str(python), "--torch-backend", "cpu",
                 "--only-binary", ":all:", "-r", str(listing)],
            ):  # fmt: skip
                done = subprocess.run(command, capture_output=True, text=True, timeout=900)
                if done.returncode:
                    raise Untestable(f"Installing failed: {done.stderr.strip()[-300:]}")
            script, report = Path(home, "probe.py"), Path(folder, "report.json")
            shutil.copy(PROBES, script)
            keep = {name: os.environ[name] for name in ("PATH", "LANG") if name in os.environ}
            try:
                done = subprocess.run(
                    [str(python), str(script), probe, str(report)],
                    cwd=home, env={**keep, **QUIET, "HOME": str(home), "TMPDIR": str(home)},
                    capture_output=True, text=True, timeout=PROBE_TIMEOUT,
                )  # fmt: skip
            except subprocess.TimeoutExpired:
                raise Untestable("The test took too long") from None
            return read_report(report, done.returncode, done.stderr)


def read_report(report: Path, code: int, stderr: str) -> Outcome:
    if not report.exists():
        raise Untestable(f"The test did not start: {stderr.strip()[-300:]}")
    data = json.loads(report.read_text())
    if data["ok"]:
        return Outcome(True)
    error = data.get("error")
    if error is None:  # Python itself died while running this step
        if code == -signal.SIGKILL:
            raise Untestable("The machine ran out of memory")
        name = signal.Signals(-code).name if code < 0 else f"exit code {code}"
        error = {"type": "Crash", "message": f"Python stopped with {name}", "final": "", "packages": [],
                 "traceback": stderr.strip()[-1500:]}  # fmt: skip
    if NOT_A_VERSION_PROBLEM.search(f"{error['type']} {error['message']} {error['final']}"):
        raise Untestable(f"The test needed something we could not give it: {error['message'][:200]}")
    return Outcome(False, data["step"], error)


def explain_conflict(stderr: str) -> str:
    """The installer's own reason, on one line."""
    text = re.sub(r"\s+", " ", stderr)
    start = text.find("Because ")
    text = text[start if start >= 0 else 0 :]
    return re.split(r"\s*hint:", text)[0].strip()[:700]


def signature(error: dict) -> str:
    """The part of an error that stays the same from machine to machine and version to version."""
    text = f"{error['type']}: {error['message'].strip().splitlines()[0] if error['message'].strip() else ''}"
    text = re.sub(r"\((?:[^()\s]*\.(?:py|so)|unknown location)\)", "", text)
    text = re.sub(r"0x[0-9a-fA-F]+", "0x0", text)
    text = re.sub(r"\d+(?:\.\w+)+(?:\+\w+)?", "<version>", text)
    return re.sub(r"\s+", " ", text).strip()[:220]


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:90].rstrip("-")


def now() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())
