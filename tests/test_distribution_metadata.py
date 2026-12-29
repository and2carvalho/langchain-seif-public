from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_python_metadata_matches_supported_release_range() -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = pyproject["project"]

    assert project["requires-python"] == ">=3.12,<3.15"
    assert "Programming Language :: Python :: 3.14" in project["classifiers"]


def test_public_sdist_excludes_internal_suite_and_release_scripts() -> None:
    manifest = (ROOT / "MANIFEST.in").read_text(encoding="utf-8")

    assert "prune tests" in manifest
    assert "prune scripts" in manifest
