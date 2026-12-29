"""Contract conformance and read-compat tests for SEIF Composition v1 (L03)."""

from __future__ import annotations

import copy
import json
import logging
import os
from types import MappingProxyType
import warnings
from pathlib import Path
from typing import Any

import pytest

from langchain_seif.canonico import digest_json
from langchain_seif.seif_editor import project as editor_project
from langchain_seif.seif_editor.project import (
    Composition,
    WorkspaceIdentity,
    WorkspaceRelation,
)

CONTRACT_ROOT = Path(
    os.environ.get(
        "SEIF_PROTOCOL_CONTRACT_DIR",
        str(Path(__file__).resolve().parents[2] / "seif-protocol-contract"),
    )
)
CORPUS_077 = CONTRACT_ROOT / "corpus" / "077-composition-v1"
CORPUS_071_LOCK = CONTRACT_ROOT / "corpus" / "071-build-capability-profile" / "fixtures" / "composition-lock.json"
CORPUS_076_PKG = CONTRACT_ROOT / "corpus" / "076-package-v1" / "valid" / "package.json"


def _loads(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _with_digest(unsigned: dict[str, Any]) -> dict[str, Any]:
    doc = dict(unsigned)
    doc["digest"] = digest_json(unsigned)
    return doc


def _sample_umbrella(schema: str = "seif-composition.v1") -> dict[str, Any]:
    return {
        "schema": schema,
        "composition_id": "comp-demo",
        "project_name": "demo",
        "project_root": "/tmp/demo-project",
        "workspace_id": "ws_demo",
        "declared_at": "2026-12-21T00:00:00+00:00",
        "workspace_count": 1,
        "workspaces": [
            {
                "workspace_id": "ws_demo",
                "name": "demo",
                "type": "umbrella",
                "root_path": "/tmp/demo-project",
                "store_path": None,
                "relation_kind": "member",
                "declared_in": "workspace.seif.json",
                "authority_ref": None,
                "governance_scope": "composition",
                "is_sovereign": True,
                "binding_status": "declared",
            }
        ],
    }


def _sample_protocol_composition() -> dict[str, Any]:
    lock_digest = "sha256:" + "3" * 64
    unsigned = {
        "schema": "seif.composition.v1",
        "id": "demo.release",
        "scope": {"kind": "project", "id": "demo"},
        "version": "1.0.0",
        "target_ref": {
            "schema": "seif.object-ref.v1",
            "kind": "workspace",
            "id": "demo.ws",
            "scope": {"kind": "project", "id": "demo"},
        },
        "project_ref": {
            "schema": "seif.object-ref.v1",
            "kind": "project",
            "id": "demo.project",
            "scope": {"kind": "project", "id": "demo"},
            "version": "1.0.0",
            "digest": "sha256:" + "1" * 64,
        },
        "composition_lock": {
            "schema": "seif.runtime.source-composition-lock.v1",
            "digest": lock_digest,
        },
        "build_profile_ref": None,
        "members": [
            {
                "package_ref": {
                    "schema": "seif.object-ref.v1",
                    "kind": "package",
                    "id": "demo.pkg",
                    "scope": {"kind": "project", "id": "demo"},
                    "version": "1.0.0",
                    "digest": "sha256:" + "2" * 64,
                },
                "composition_point_id": "main-view",
                "target_ref": {
                    "schema": "seif.object-ref.v1",
                    "kind": "view-source",
                    "id": "main",
                    "scope": {"kind": "project", "id": "demo"},
                },
            }
        ],
    }
    return _with_digest(unsigned)


def _umbrella_composition(**kwargs: Any) -> Composition:
    rel = WorkspaceRelation(
        workspace=WorkspaceIdentity(
            workspace_id="ws_demo",
            workspace_type="umbrella",
            name="demo",
            root_path="/tmp/demo-project",
            store_path=None,
            declared_at="2026-12-21T00:00:00+00:00",
            binding="composition_root",
        ),
        relation_kind="member",
        declared_in="workspace.seif.json",
        governance_scope="composition",
        is_sovereign=True,
        binding_status="declared",
    )
    return Composition(
        composition_id="comp-demo",
        project_root=Path("/tmp/demo-project"),
        project_name="demo",
        declared_workspaces=(rel,),
        workspace_id="ws_demo",
        **kwargs,
    )


def test_default_composition_emits_canonical_schema():
    comp = _umbrella_composition()
    assert comp.schema == "seif.composition.v1"
    assert comp.to_dict()["schema"] == "seif.composition.v1"


def test_legacy_constructor_schema_warns_and_writer_emits_canonical_only(caplog: pytest.LogCaptureFixture):
    with caplog.at_level(logging.WARNING, logger="langchain_seif.seif_editor.project"):
        with pytest.warns(DeprecationWarning, match="seif-composition.v1"):
            comp = _umbrella_composition(schema="seif-composition.v1")
    assert comp.schema == "seif.composition.v1"
    assert comp.to_dict()["schema"] == "seif.composition.v1"
    assert any("seif-composition.v1" in rec.message for rec in caplog.records)


def test_from_dict_legacy_umbrella_accepts_with_warning_and_writes_canonical(caplog: pytest.LogCaptureFixture):
    legacy = _sample_umbrella("seif-composition.v1")
    with caplog.at_level(logging.WARNING, logger="langchain_seif.seif_editor.project"):
        with pytest.warns(DeprecationWarning, match="seif-composition.v1"):
            comp = Composition.from_dict(legacy)
    assert comp.composition_id == "comp-demo"
    assert comp.workspace_id == "ws_demo"
    assert comp.workspace_count == 1
    assert comp.get_workspace("ws_demo") is not None
    assert comp.schema == "seif.composition.v1"
    emitted = comp.to_dict()
    assert emitted["schema"] == "seif.composition.v1"
    assert any("seif-composition.v1" in rec.message for rec in caplog.records)


def test_from_dict_unknown_schema_rejected():
    bad = _sample_umbrella("seif.composition.v99")
    with pytest.raises(ValueError, match="schema"):
        Composition.from_dict(bad)


def test_umbrella_only_cannot_emit_fake_protocol_document():
    comp = _umbrella_composition()
    with pytest.raises(ValueError, match="missing required"):
        comp.to_protocol_dict()


def test_protocol_composition_roundtrip_exact():
    doc = _sample_protocol_composition()
    comp = Composition.from_protocol_dict(doc, project_root=Path("/tmp/demo-project"))
    assert comp.schema == "seif.composition.v1"
    assert comp.composition_id == "demo.release"
    assert comp.version == "1.0.0"
    assert comp.digest == doc["digest"]
    emitted = comp.to_protocol_dict()
    assert emitted == doc
    assert emitted["schema"] == "seif.composition.v1"


def test_parse_composition_v1_legacy_protocol_warns_and_normalizes(caplog: pytest.LogCaptureFixture):
    canonical = _sample_protocol_composition()
    unsigned_legacy = {k: v for k, v in canonical.items() if k != "digest"}
    unsigned_legacy["schema"] = "seif-composition.v1"
    legacy_doc = _with_digest(unsigned_legacy)

    with caplog.at_level(logging.WARNING, logger="langchain_seif.seif_editor.project"):
        with pytest.warns(DeprecationWarning, match="seif-composition.v1"):
            normalized = editor_project.parse_composition_v1(legacy_doc)

    assert normalized["schema"] == "seif.composition.v1"
    assert normalized["digest"] == canonical["digest"]
    assert normalized == canonical
    assert any("seif-composition.v1" in rec.message for rec in caplog.records)


def test_validate_composition_v1_rejects_bad_vectors():
    base = _sample_protocol_composition()

    # digest mismatch
    bad_digest = copy.deepcopy(base)
    bad_digest["digest"] = "sha256:" + "0" * 64
    with pytest.raises(ValueError, match="digest"):
        editor_project.validate_composition_v1(bad_digest)

    # unknown extra property
    extra = {k: v for k, v in base.items() if k != "digest"}
    extra["unexpected"] = True
    with pytest.raises(ValueError, match="unexpected|unknown|properties"):
        editor_project.validate_composition_v1(_with_digest(extra))

    # empty members
    empty_members = {k: v for k, v in base.items() if k != "digest"}
    empty_members["members"] = []
    with pytest.raises(ValueError, match="members"):
        editor_project.validate_composition_v1(_with_digest(empty_members))

    # unpinned project_ref
    unpinned_proj = copy.deepcopy({k: v for k, v in base.items() if k != "digest"})
    unpinned_proj["project_ref"].pop("digest")
    with pytest.raises(ValueError, match="project_ref"):
        editor_project.validate_composition_v1(_with_digest(unpinned_proj))

    # duplicate member
    dup_member = copy.deepcopy({k: v for k, v in base.items() if k != "digest"})
    dup_member["members"].append(copy.deepcopy(dup_member["members"][0]))
    with pytest.raises(ValueError, match="duplicate|order"):
        editor_project.validate_composition_v1(_with_digest(dup_member))

    # unsorted distinct targets at same composition point
    unsorted = copy.deepcopy({k: v for k, v in base.items() if k != "digest"})
    m1 = copy.deepcopy(unsorted["members"][0])
    m2 = copy.deepcopy(unsorted["members"][0])
    m1["target_ref"]["id"] = "z-view"
    m2["target_ref"]["id"] = "a-view"
    unsorted["members"] = [m1, m2]
    with pytest.raises(ValueError, match="order"):
        editor_project.validate_composition_v1(_with_digest(unsorted))


@pytest.mark.skipif(not CORPUS_077.is_dir(), reason="seif-protocol-contract corpus 077 not present")
def test_corpus_077_composition_valid_and_invalid_vectors():
    index = _loads(CORPUS_077 / "index.json")
    lock_doc = _loads(CORPUS_071_LOCK)
    pkg_doc = _loads(CORPUS_076_PKG)

    checked_valid = 0
    for relative in index["valid"]:
        document = _loads(CORPUS_077 / relative)
        if document.get("schema") != "seif.composition.v1":
            continue
        checked_valid += 1
        editor_project.validate_composition_v1(
            document,
            composition_lock_doc=lock_doc,
            package_docs=[pkg_doc],
        )
        comp = Composition.from_protocol_dict(document, project_root=Path("/tmp/corpus-demo"))
        assert comp.to_protocol_dict() == document
    assert checked_valid >= 1

    checked_invalid = 0
    for relative in index["invalid"]:
        document = _loads(CORPUS_077 / relative)
        if document.get("schema") != "seif.composition.v1":
            continue
        checked_invalid += 1
        with pytest.raises(ValueError):
            editor_project.validate_composition_v1(
                document,
                composition_lock_doc=lock_doc,
                package_docs=[pkg_doc],
            )
    assert checked_invalid >= 1

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        editor_project.validate_composition_v1(
            _loads(CORPUS_077 / "valid/composition.json"),
            composition_lock_doc=lock_doc,
            package_docs=[pkg_doc],
        )
    assert not caught


def test_validate_composition_v1_hardening_edge_cases():
    base = _sample_protocol_composition()

    # Trailing newline must not bypass fullmatch on id or digest
    bad_id = {k: v for k, v in base.items() if k != "digest"}
    bad_id["id"] = "demo.release\n"
    with pytest.raises(ValueError, match="id"):
        editor_project.validate_composition_v1(_with_digest(bad_id))

    bad_digest_nl = copy.deepcopy(base)
    bad_digest_nl["digest"] = base["digest"] + "\n"
    with pytest.raises(ValueError, match="digest"):
        editor_project.validate_composition_v1(bad_digest_nl)

    # Non-string key rejected cleanly
    bad_key: dict[Any, Any] = copy.deepcopy(base)
    bad_key[123] = "nope"
    with pytest.raises(ValueError, match="non-string"):
        editor_project.validate_composition_v1(bad_key)

    # Lone UTF-16 surrogate rejected cleanly
    bad_surrogate = copy.deepcopy(base)
    bad_surrogate["version"] = "1.0.0-\ud800"
    with pytest.raises(ValueError, match="surrogate"):
        editor_project.validate_composition_v1(bad_surrogate)

    # Immutable MappingProxyType and tuple trees accepted cleanly
    frozen = MappingProxyType(
        {
            **base,
            "scope": MappingProxyType(base["scope"]),
            "members": tuple(MappingProxyType(m) for m in base["members"]),
        }
    )
    editor_project.validate_composition_v1(frozen)
    parsed = editor_project.parse_composition_v1(frozen)
    assert parsed == base

    # Invalid composition_lock_doc type rejected cleanly
    with pytest.raises(ValueError, match="composition_lock_doc"):
        editor_project.validate_composition_v1(base, composition_lock_doc=["not-a-dict"])  # type: ignore[arg-type]


def test_validate_composition_v1_package_docs_validation():
    base = _sample_protocol_composition()
    valid_pkg_unsigned = {
        "schema": "seif.package.v1",
        "id": "demo.pkg",
        "scope": {"kind": "project", "id": "demo"},
        "version": "1.0.0",
        "composition_points": [{"id": "main-view"}],
    }
    valid_pkg = _with_digest(valid_pkg_unsigned)
    base_with_pkg_unsigned = copy.deepcopy({k: v for k, v in base.items() if k != "digest"})
    base_with_pkg_unsigned["members"][0]["package_ref"]["digest"] = valid_pkg["digest"]
    base_with_pkg = _with_digest(base_with_pkg_unsigned)

    editor_project.validate_composition_v1(base_with_pkg, package_docs=[valid_pkg])

    # Duplicate package pin rejected
    with pytest.raises(ValueError, match="duplicate package pin"):
        editor_project.validate_composition_v1(base_with_pkg, package_docs=[valid_pkg, copy.deepcopy(valid_pkg)])

    # Missing required property in package manifest rejected
    missing_points = {k: v for k, v in valid_pkg.items() if k != "composition_points"}
    with pytest.raises(ValueError, match="composition_points"):
        editor_project.validate_composition_v1(base_with_pkg, package_docs=[missing_points])

    # Wrong package schema rejected
    bad_schema_pkg = _with_digest({**valid_pkg_unsigned, "schema": "seif.package.v0"})
    with pytest.raises(ValueError, match="schema"):
        editor_project.validate_composition_v1(base_with_pkg, package_docs=[bad_schema_pkg])

    # Tampered package manifest (digest mismatch) rejected
    tampered_pkg = copy.deepcopy(valid_pkg)
    tampered_pkg["composition_points"] = [{"id": "other-view"}]
    with pytest.raises(ValueError, match="digest"):
        editor_project.validate_composition_v1(base_with_pkg, package_docs=[tampered_pkg])

    # Duplicate composition_points[].id rejected
    dup_point_pkg = _with_digest(
        {
            **valid_pkg_unsigned,
            "composition_points": [{"id": "main-view"}, {"id": "main-view"}],
        }
    )
    dup_base_unsigned = copy.deepcopy({k: v for k, v in base.items() if k != "digest"})
    dup_base_unsigned["members"][0]["package_ref"]["digest"] = dup_point_pkg["digest"]
    with pytest.raises(ValueError, match="duplicate composition point id"):
        editor_project.validate_composition_v1(_with_digest(dup_base_unsigned), package_docs=[dup_point_pkg])

    # Invalid composition point entry rejected
    bad_point = _with_digest({**valid_pkg_unsigned, "composition_points": [{}]})
    with pytest.raises(ValueError, match="missing 'id'"):
        editor_project.validate_composition_v1(base_with_pkg, package_docs=[bad_point])


def test_validate_composition_v1_rejects_conflicting_pins_and_boundaries():
    base = _sample_protocol_composition()

    # Conflicting version/digest for same (package identity, point, target) rejected
    conflicting = copy.deepcopy({k: v for k, v in base.items() if k != "digest"})
    m2 = copy.deepcopy(conflicting["members"][0])
    m2["package_ref"]["version"] = "2.0.0"
    m2["package_ref"]["digest"] = "sha256:" + "9" * 64
    conflicting["members"].append(m2)
    with pytest.raises(ValueError, match="conflicting binding"):
        editor_project.validate_composition_v1(_with_digest(conflicting))

    # Unpinned build_profile_ref rejected
    unpinned_profile = copy.deepcopy({k: v for k, v in base.items() if k != "digest"})
    unpinned_profile["build_profile_ref"] = {
        "schema": "seif.object-ref.v1",
        "kind": "build-profile",
        "id": "default",
        "scope": {"kind": "project", "id": "demo"},
    }
    with pytest.raises(ValueError, match="build_profile_ref"):
        editor_project.validate_composition_v1(_with_digest(unpinned_profile))

    # Unpinned members[].package_ref rejected
    unpinned_pkg = copy.deepcopy({k: v for k, v in base.items() if k != "digest"})
    unpinned_pkg["members"][0]["package_ref"].pop("version")
    with pytest.raises(ValueError, match="package_ref"):
        editor_project.validate_composition_v1(_with_digest(unpinned_pkg))

    # Wrong project_ref.kind / package_ref.kind / composition_lock.schema / objectRef.schema
    wrong_proj_kind = copy.deepcopy({k: v for k, v in base.items() if k != "digest"})
    wrong_proj_kind["project_ref"]["kind"] = "workspace"
    with pytest.raises(ValueError, match="project_ref.kind"):
        editor_project.validate_composition_v1(_with_digest(wrong_proj_kind))

    wrong_pkg_kind = copy.deepcopy({k: v for k, v in base.items() if k != "digest"})
    wrong_pkg_kind["members"][0]["package_ref"]["kind"] = "workspace"
    with pytest.raises(ValueError, match="package_ref.kind"):
        editor_project.validate_composition_v1(_with_digest(wrong_pkg_kind))

    wrong_lock_schema = copy.deepcopy({k: v for k, v in base.items() if k != "digest"})
    wrong_lock_schema["composition_lock"]["schema"] = "seif.runtime.other-lock.v1"
    with pytest.raises(ValueError, match="composition_lock.schema"):
        editor_project.validate_composition_v1(_with_digest(wrong_lock_schema))

    wrong_ref_schema = copy.deepcopy({k: v for k, v in base.items() if k != "digest"})
    wrong_ref_schema["target_ref"]["schema"] = "seif.object-ref.v0"
    with pytest.raises(ValueError, match="target_ref.schema"):
        editor_project.validate_composition_v1(_with_digest(wrong_ref_schema))

    # composition_lock_doc digest mismatch rejected
    with pytest.raises(ValueError, match="composition_lock.digest"):
        editor_project.validate_composition_v1(base, composition_lock_doc={"different": True})

    # Boundary lengths (id: 128 ok, 129 fail; text: 512 ok, 513 fail; ctrl char fail)
    id_128 = copy.deepcopy({k: v for k, v in base.items() if k != "digest"})
    id_128["id"] = "a" * 128
    editor_project.validate_composition_v1(_with_digest(id_128))
    id_129 = copy.deepcopy({k: v for k, v in base.items() if k != "digest"})
    id_129["id"] = "a" * 129
    with pytest.raises(ValueError, match="id"):
        editor_project.validate_composition_v1(_with_digest(id_129))

    ver_512 = copy.deepcopy({k: v for k, v in base.items() if k != "digest"})
    ver_512["version"] = "v" * 512
    editor_project.validate_composition_v1(_with_digest(ver_512))
    ver_513 = copy.deepcopy({k: v for k, v in base.items() if k != "digest"})
    ver_513["version"] = "v" * 513
    with pytest.raises(ValueError, match="version"):
        editor_project.validate_composition_v1(_with_digest(ver_513))

    ver_ctrl = copy.deepcopy({k: v for k, v in base.items() if k != "digest"})
    ver_ctrl["version"] = "1.0.0\x00"
    with pytest.raises(ValueError, match="version"):
        editor_project.validate_composition_v1(_with_digest(ver_ctrl))

    # Legacy protocol doc with invalid digest rejected
    bad_legacy = copy.deepcopy({k: v for k, v in base.items() if k != "digest"})
    bad_legacy["schema"] = "seif-composition.v1"
    bad_legacy["digest"] = "sha256:" + "0" * 64
    with pytest.raises(ValueError, match="digest"):
        editor_project.parse_composition_v1(bad_legacy)

    # to_protocol_dict rejects mismatched self.digest
    comp = Composition.from_protocol_dict(base)
    tampered_comp = copy.deepcopy(comp)
    object.__setattr__(tampered_comp, "digest", "sha256:" + "0" * 64)
    with pytest.raises(ValueError, match="digest"):
        tampered_comp.to_protocol_dict()

    # to_protocol_dict accepts immutable MappingProxyType fields
    frozen_comp = copy.deepcopy(comp)
    object.__setattr__(frozen_comp, "scope", MappingProxyType(dict(comp.scope or {})))
    assert frozen_comp.to_protocol_dict() == base


def test_from_protocol_dict_decouples_raw_and_typed_fields():
    doc = _sample_protocol_composition()
    comp = Composition.from_protocol_dict(doc, project_root=Path("/tmp/demo-project"))
    comp.raw["scope"]["id"] = "mutated"
    comp.raw["members"][0]["composition_point_id"] = "mutated-point"
    assert comp.scope == {"kind": "project", "id": "demo"}
    assert comp.members[0]["composition_point_id"] == "main-view"


def test_from_dict_error_routing_and_warning_stacklevel():
    # Malformed protocol doc (no digest, no composition_id) routes to protocol validation
    partial_proto = {
        "schema": "seif.composition.v1",
        "id": "demo.partial",
        "scope": {"kind": "project", "id": "demo"},
    }
    with pytest.raises(ValueError, match="missing required properties"):
        Composition.from_dict(partial_proto)

    # Umbrella doc missing required field reports umbrella error
    incomplete_umbrella = {
        "schema": "seif.composition.v1",
        "composition_id": "comp-demo",
        "project_root": "/tmp/demo",
        "project_name": "demo",
    }
    with pytest.raises(ValueError, match="umbrella composition.*workspace_id"):
        Composition.from_dict(incomplete_umbrella)

    # Umbrella doc with non-list workspaces rejected cleanly
    bad_workspaces = {
        **_sample_umbrella("seif.composition.v1"),
        "workspaces": "not-a-list",
    }
    with pytest.raises(ValueError, match="workspaces.*list"):
        Composition.from_dict(bad_workspaces)

    # DeprecationWarning points to this test file (never project.py) for ALL 5 entry points
    this_file = Path(__file__).resolve()
    legacy = _sample_umbrella("seif-composition.v1")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        Composition.from_dict(legacy)
    assert caught and Path(caught[0].filename).resolve() == this_file

    canonical = _sample_protocol_composition()
    legacy_proto_unsigned = {k: v for k, v in canonical.items() if k != "digest"}
    legacy_proto_unsigned["schema"] = "seif-composition.v1"
    legacy_proto = _with_digest(legacy_proto_unsigned)

    with warnings.catch_warnings(record=True) as caught_parse:
        warnings.simplefilter("always")
        editor_project.parse_composition_v1(legacy_proto)
    assert caught_parse and Path(caught_parse[0].filename).resolve() == this_file

    with warnings.catch_warnings(record=True) as caught_from_proto:
        warnings.simplefilter("always")
        Composition.from_protocol_dict(legacy_proto)
    assert caught_from_proto and Path(caught_from_proto[0].filename).resolve() == this_file

    with warnings.catch_warnings(record=True) as caught_from_dict_proto:
        warnings.simplefilter("always")
        Composition.from_dict(legacy_proto)
    assert caught_from_dict_proto and Path(caught_from_dict_proto[0].filename).resolve() == this_file

    with warnings.catch_warnings(record=True) as caught_init:
        warnings.simplefilter("always")
        _umbrella_composition(schema="seif-composition.v1")
    assert caught_init and Path(caught_init[0].filename).resolve() == this_file
