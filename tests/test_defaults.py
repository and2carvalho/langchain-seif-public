"""Gates for the opt-in, content-pinned default collection."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest

from langchain_seif.canonico import digest_json, digest_manifesto_pasta
from langchain_seif.defaults import (
    DefaultNotFound,
    DefaultsAnchorRequired,
    DefaultsCollection,
    DefaultsIntegrityError,
    PolicyWideningDenied,
    collection_schema,
    load_collection_from_path,
    load_default_collection,
    resolve_context_policy,
    select_defaults,
    stage_local_candidate,
)
from langchain_seif.defaults.manifest import _path_records

ROOT = Path(__file__).resolve().parents[1]
PIN = "sha256:0a8f14f6ee6aa6a1c5ccd0d4f33d03899b4b0cf026d9f8b42dafcd2a4e1c0824"


def _fixture_collection(tmp_path: Path, *, kind: str = "skill") -> tuple[DefaultsCollection, Path, Path]:
    assets_root = tmp_path / "assets"
    package_path = "demo"
    content_root = assets_root / package_path
    content_root.mkdir(parents=True)
    if kind == "context_policy":
        content = {
            "protocol": "SEIF-CONTEXT-POLICY-v1",
            "profile": "generic-test",
            "verbs": {
                "implement": {
                    "expand": True,
                    "layer_limits": {"decision": 4, "invariant": 8},
                    "min_relevance": 0,
                    "budget": 8000,
                    "max_age_seconds": 3600,
                    "required_layers": ["decision", "invariant"],
                }
            },
        }
        (content_root / "policy.json").write_text(json.dumps(content), encoding="utf-8")
    else:
        (content_root / "SKILL.md").write_text(
            "---\nname: demo-skill\ndescription: Generic test skill.\nlicense: MIT\n---\n\nRead-only fixture.\n",
            encoding="utf-8",
        )
    records = _path_records(content_root)
    item_id = "policy/demo" if kind == "context_policy" else "demo-skill"
    version = "sha256:" + "1" * 64
    item = {
        "id": item_id,
        "kind": kind,
        "origin": {
            "system": "seif",
            "workspace_id": "ws_fixture123",
            "asset_id": item_id,
            "source_path": "github.com/example/fixture/asset",
            "version_digest": version,
        },
        "version": version,
        "digest": digest_manifesto_pasta(records),
        "license": "MIT",
        "classification": "INTERNAL",
        "promotion": {
            "decision_id": "decision-fixture-promotion",
            "decision_digest": "sha256:" + "2" * 64,
            "environment": "live",
            "label": "production",
        },
        "package_path": package_path,
        "files": [
            {"path": record["caminho"], "sha256": record["sha256"], "size": record["tamanho"]}
            for record in records
        ],
    }
    payload = {
        "protocol": "LANGCHAIN-SEIF-DEFAULTS-v1",
        "collection_id": "fixture-defaults",
        "version": "1.0.0",
        "digest": "sha256:" + "0" * 64,
        "items": [item],
    }
    collection = DefaultsCollection.model_validate(payload)
    payload["digest"] = digest_json(collection.digest_payload())
    manifest_path = tmp_path / "collection.json"
    manifest_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    collection = load_collection_from_path(
        manifest_path, assets_root=assets_root, expected_digest=payload["digest"]
    )
    return collection, manifest_path, assets_root


def test_gate1_promoted_assets_and_manifest_digest_are_pinned_and_reproducible():
    with pytest.raises(DefaultsAnchorRequired):
        load_default_collection()
    collection = load_default_collection(expected_digest=PIN)
    assert digest_json(collection.digest_payload()) == collection.digest
    assert {item.id for item in collection.items} == {
        "seif-asset-promotion", "seif-context-cascade", "seif-headless-browser"
    }
    for item in collection.items:
        assert item.origin.system == "seif"
        assert item.origin.version_digest == item.version
        assert item.license == "MIT"
        assert item.classification == "INTERNAL"
        assert item.promotion.label == "production"
        assert item.promotion.decision_id.startswith("decision-")
    schema_path = ROOT / "src/langchain_seif/defaults/collection.schema.json"
    assert json.loads(schema_path.read_text()) == collection_schema()
    assert collection.items == load_default_collection(expected_digest=PIN).items


def test_gate2_package_byte_change_breaks_item_digest(tmp_path: Path):
    _collection, manifest, assets_root = _fixture_collection(tmp_path)
    skill = assets_root / "demo/SKILL.md"
    skill.write_text(skill.read_text() + "changed\n", encoding="utf-8")
    with pytest.raises(DefaultsIntegrityError, match="file list/digests"):
        load_collection_from_path(manifest, assets_root=assets_root, expected_digest=json.loads(manifest.read_text())["digest"])


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda data: data["items"][0].update(classification="CONFIDENTIAL"), "classification"),
        (lambda data: data["items"][0]["origin"].update(asset_id="other-asset"), "origin"),
        (lambda data: data["items"][0].update(digest="sha256:" + "9" * 64), "digest"),
    ],
)
def test_gate2_classification_origin_and_digest_changes_are_rejected(
    tmp_path: Path, change, message: str
):
    _collection, manifest, assets_root = _fixture_collection(tmp_path)
    data = json.loads(manifest.read_text())
    change(data)
    manifest.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(DefaultsIntegrityError):
        load_collection_from_path(manifest, assets_root=assets_root, expected_digest=data["digest"])


def test_gate3_default_selection_is_explicit_and_override_only_narrows():
    collection = load_default_collection(expected_digest=PIN)
    fixture_dir = ROOT / "tests/fixtures/defaults-projects"
    full = json.loads((fixture_dir / "full-defaults.json").read_text())
    restricted = json.loads((fixture_dir / "restricted-defaults.json").read_text())
    assert len(select_defaults(collection, include_ids=full["include_ids"])) == len(collection.items)
    narrowed = select_defaults(collection, include_ids=restricted["include_ids"])
    assert [item.id for item in narrowed] == ["seif-context-cascade"]
    with pytest.raises(DefaultNotFound, match="unknown or unapproved"):
        select_defaults(collection, include_ids=["tool/unknown"])


def test_gate3_tool_declarations_are_data_only_and_unapproved_tools_stay_blocked(tmp_path: Path):
    content_root = tmp_path / "assets/tool"
    content_root.mkdir(parents=True)
    tool = {
        "verb": "context inspect",
        "description": "A test-only declaration.",
        "input_schema": {"type": "object"},
        "authorization": "required",
    }
    version = "sha256:" + "3" * 64
    item = {
        "id": "tool/context-inspect",
        "kind": "tool",
        "origin": {"system": "seif", "workspace_id": "ws_fixture123", "asset_id": "tool/context-inspect",
                   "source_path": "github.com/example/fixture/tool", "version_digest": version},
        "version": version,
        "digest": digest_json(tool),
        "license": "MIT",
        "classification": "INTERNAL",
        "promotion": {"decision_id": "decision-fixture-promotion", "decision_digest": "sha256:" + "4" * 64,
                       "environment": "live", "label": "production"},
        "tool": tool,
    }
    payload = {"protocol": "LANGCHAIN-SEIF-DEFAULTS-v1", "collection_id": "fixture-tools", "version": "1.0.0",
               "digest": "sha256:" + "0" * 64, "items": [item]}
    collection = DefaultsCollection.model_validate(payload)
    payload["digest"] = digest_json(collection.digest_payload())
    collection = DefaultsCollection.model_validate(payload)
    assert select_defaults(collection)[0].tool.authorization == "required"
    assert not hasattr(collection.items[0].tool, "executor")
    with pytest.raises(DefaultNotFound):
        select_defaults(collection, include_ids=["tool/unknown"])


def test_gate4_context_policy_reference_digest_and_override_intersection(tmp_path: Path):
    collection, manifest, assets_root = _fixture_collection(tmp_path, kind="context_policy")
    loaded = load_collection_from_path(manifest, assets_root=assets_root,
                                       expected_digest=collection.digest)
    base = resolve_context_policy(loaded, "policy/demo", assets_root=assets_root)
    assert base["verbs"]["implement"]["budget"] == 8000
    effective = resolve_context_policy(
        loaded,
        "policy/demo",
        assets_root=assets_root,
        override={"verbs": {"implement": {
            "expand": False,
            "layer_limits": {"decision": 2},
            "budget": 12000,
            "max_age_seconds": 1800,
            "min_relevance": 0.2,
            "required_layers": ["decision"],
        }}},
    )
    verb = effective["verbs"]["implement"]
    assert verb["expand"] is False
    assert verb["budget"] == 8000
    assert verb["max_age_seconds"] == 1800
    assert verb["layer_limits"] == {"decision": 2, "invariant": 8}
    assert verb["required_layers"] == ["decision", "invariant"]
    with pytest.raises(PolicyWideningDenied):
        resolve_context_policy(loaded, "policy/demo", assets_root=assets_root,
                               override={"verbs": {"new-verb": {"budget": 1}}})


def test_gate4_rejects_string_expand_in_override_and_pinned_source(tmp_path: Path):
    collection, manifest, assets_root = _fixture_collection(tmp_path, kind="context_policy")
    with pytest.raises(PolicyWideningDenied, match="expand"):
        resolve_context_policy(
            collection,
            "policy/demo",
            assets_root=assets_root,
            override={"verbs": {"implement": {"expand": "false"}}},
        )

    policy_path = assets_root / "demo" / "policy.json"
    policy = json.loads(policy_path.read_text(encoding="utf-8"))
    policy["verbs"]["implement"]["expand"] = "false"
    policy_path.write_text(json.dumps(policy), encoding="utf-8")

    payload = json.loads(manifest.read_text(encoding="utf-8"))
    records = _path_records(assets_root / "demo")
    payload["items"][0]["files"] = [
        {"path": record["caminho"], "sha256": record["sha256"], "size": record["tamanho"]}
        for record in records
    ]
    payload["items"][0]["digest"] = digest_manifesto_pasta(records)
    payload["digest"] = "sha256:" + "0" * 64
    candidate = DefaultsCollection.model_validate(payload)
    payload["digest"] = digest_json(candidate.digest_payload())
    manifest.write_text(json.dumps(payload), encoding="utf-8")
    loaded = load_collection_from_path(
        manifest, assets_root=assets_root, expected_digest=payload["digest"]
    )
    with pytest.raises(DefaultsIntegrityError, match="expand"):
        resolve_context_policy(loaded, "policy/demo", assets_root=assets_root)


@pytest.mark.parametrize(
    "override",
    [
        {"budget": "100"},
        {"max_age_seconds": True},
        {"min_relevance": True},
        {"layer_limits": {"decision": "2"}},
        {"required_layers": "decision"},
    ],
)
def test_gate4_rejects_coerced_override_values(tmp_path: Path, override: dict[str, object]):
    collection, _, assets_root = _fixture_collection(tmp_path, kind="context_policy")
    with pytest.raises(PolicyWideningDenied):
        resolve_context_policy(
            collection,
            "policy/demo",
            assets_root=assets_root,
            override={"verbs": {"implement": override}},
        )


@pytest.mark.parametrize("format", ["agent-skill", "agents-md", "catalog-json"])
def test_gate5_local_imports_are_candidates_only_and_never_execute(tmp_path: Path, format: str):
    marker = tmp_path / "executed.txt"
    if format == "agent-skill":
        source_path = tmp_path / "incoming-skill"
        source_path.mkdir()
        (source_path / "SKILL.md").write_text(
            "---\nname: incoming-skill\ndescription: Candidate only.\nlicense: MIT\n---\n", encoding="utf-8"
        )
        (source_path / "scripts").mkdir()
        (source_path / "scripts/never-run.py").write_text(
            f"from pathlib import Path\nPath({str(marker)!r}).write_text('ran')\n", encoding="utf-8"
        )
    elif format == "agents-md":
        source_path = tmp_path / "AGENTS.md"
        source_path.write_text("# Candidate instructions\n", encoding="utf-8")
    else:
        source_path = tmp_path / "catalog.json"
        source_path.write_text('{"items": []}\n', encoding="utf-8")
    candidate = stage_local_candidate(source_path, format=format, source="local-test-source", license="MIT")
    assert candidate["status"] == "candidate"
    assert candidate["promoted"] is False
    assert candidate["included_in_defaults"] is False
    assert candidate["source"] == "local-test-source"
    assert candidate["license"] == "MIT"
    assert not marker.exists()


def test_gate6_built_wheel_contains_and_serves_defaults_to_clean_client(tmp_path: Path):
    project = tmp_path / "build-source"
    project.mkdir()
    shutil.copy2(ROOT / "pyproject.toml", project / "pyproject.toml")
    shutil.copytree(ROOT / "src", project / "src")
    project_config = tomllib.loads((project / "pyproject.toml").read_text(encoding="utf-8"))
    metadata = project_config["project"]
    package_data = project_config["tool"]["setuptools"]["package-data"]
    setup_code = (
        "from setuptools import find_packages, setup\n"
        f"setup(name={metadata['name']!r}, version={metadata['version']!r}, "
        f"packages=find_packages('src'), package_dir={{'': 'src'}}, "
        f"package_data={package_data!r}, include_package_data=True, "
        f"python_requires={metadata['requires-python']!r}, zip_safe=False)\n"
    )
    (project / "setup.py").write_text(setup_code, encoding="utf-8")
    wheelhouse = tmp_path / "wheelhouse"
    wheelhouse.mkdir()
    builder = next((candidate for candidate in (sys.executable, "/usr/bin/python3")
                    if subprocess.run([candidate, "-c", "import setuptools, wheel"],
                                      check=False, capture_output=True).returncode == 0), None)
    if builder is None:
        pytest.skip("no local setuptools/wheel builder; dependencies were not installed")
    build = subprocess.run([builder, "setup.py", "bdist_wheel", "--dist-dir", str(wheelhouse)],
                           cwd=project, check=False, timeout=120, capture_output=True, text=True)
    assert build.returncode == 0, build.stderr
    wheel = next(wheelhouse.glob("*.whl"))
    unpacked = tmp_path / "clean-client"
    unpacked.mkdir()
    with zipfile.ZipFile(wheel) as archive:
        archive.extractall(unpacked)
    client_code = (
        "import json; from importlib.resources import files; "
        "from langchain_seif.defaults import load_default_collection; "
        "manifest=json.loads(files('langchain_seif.defaults').joinpath('collection.json').read_text()); "
        "collection=load_default_collection(expected_digest=manifest['digest']); "
        "print(collection.collection_id, len(collection.items))"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = str(unpacked)
    result = subprocess.run([sys.executable, "-c", client_code], cwd=tmp_path, env=env,
                            check=True, timeout=30, capture_output=True, text=True)
    assert result.stdout.strip() == "seif-generic-defaults 3"
