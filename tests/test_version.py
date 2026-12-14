import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def test_version_matches_changelog():
    # The same gate the release build runs, so a drift fails on every push
    # rather than only when main is built.
    result = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "check_version.py")],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_requirements_match_pyproject():
    # requirements.txt (a plain 'pip install -r') and pyproject.toml (a pip
    # install of the package) list the same three dependencies; two lists
    # drift unless something checks.
    tomllib = pytest.importorskip("tomllib")  # stdlib from 3.11
    with open(ROOT / "pyproject.toml", "rb") as fh:
        declared = tomllib.load(fh)["project"]["dependencies"]

    lines = (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
    required = [ln.strip() for ln in lines if ln.strip() and not ln.startswith("#")]

    assert sorted(required) == sorted(declared)


def test_build_pins_are_inside_the_declared_ranges():
    # The release exe is built from requirements-build.txt's exact versions.
    # Each must be one the package itself says it accepts, or the exe would
    # ship a combination no install from pyproject.toml could produce.
    tomllib = pytest.importorskip("tomllib")  # stdlib from 3.11
    from packaging.requirements import Requirement

    with open(ROOT / "pyproject.toml", "rb") as fh:
        declared = {
            Requirement(r).name.lower(): Requirement(r).specifier
            for r in tomllib.load(fh)["project"]["dependencies"]
        }
    pins = {}
    for line in (ROOT / "requirements-build.txt").read_text(encoding="utf-8").splitlines():
        line = line.split("#")[0].strip()
        if line:
            req = Requirement(line)
            pins[req.name.lower()] = next(iter(req.specifier)).version

    for name, specifier in declared.items():
        assert name in pins, f"{name} is not pinned in requirements-build.txt"
        assert specifier.contains(pins[name]), f"{name}=={pins[name]} is outside {specifier}"
