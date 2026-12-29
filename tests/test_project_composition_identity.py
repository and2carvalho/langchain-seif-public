from __future__ import annotations

import json
from pathlib import Path

from langchain_seif.seif_editor.project import Project


def _project(root: Path) -> Project:
    return Project(workspace_id="ws_project", root=root, name="project")


def _simulation(root: Path, label: str) -> Path:
    path = root / "dev-pod" / "workspaces" / label
    path.mkdir(parents=True)
    return path


def _relation(project: Project, label: str):
    return next(
        rel for rel in project.composition().declared_workspaces
        if rel.workspace.name == label
    )


def test_unmarked_simulation_keeps_identity_unknown_and_is_not_openable(tmp_path: Path):
    _simulation(tmp_path, "temporary-view")
    project = _project(tmp_path)

    relation = _relation(project, "temporary-view")

    assert relation.workspace.workspace_id is None
    assert relation.is_sovereign is False
    assert relation.binding_status == "unavailable"
    assert relation.workspace.name == "temporary-view"
    assert project.get_workspace("sim-temporary-view") is None
    assert next(
        item for item in project.composition().to_dict()["workspaces"]
        if item["name"] == "temporary-view"
    )["workspace_id"] is None
    assert relation.workspace.workspace_id not in {
        f"sim-{relation.workspace.name}", f"ws_{relation.workspace.name}"
    }


def test_malformed_or_missing_workspace_id_markers_remain_unknown(tmp_path: Path):
    cases = {
        "bad-json": "{not-json",
        "non-object": json.dumps(["workspace"]),
        "missing-id": json.dumps({"name": "simulation"}),
        "blank-id": json.dumps({"workspace_id": "  "}),
        "non-string-id": json.dumps({"workspace_id": 7}),
    }
    project = _project(tmp_path)
    for label, marker in cases.items():
        path = _simulation(tmp_path, label)
        (path / "workspace.seif.json").write_text(marker, encoding="utf-8")

    for label in cases:
        relation = _relation(project, label)
        assert relation.workspace.workspace_id is None
        assert relation.is_sovereign is False
        assert relation.binding_status == "unknown"


def test_valid_declared_identity_is_exact_and_materialized_requires_store(tmp_path: Path):
    path = _simulation(tmp_path, "second-project")
    (path / "workspace.seif.json").write_text(
        json.dumps({"workspace_id": "ws_exact_02"}), encoding="utf-8"
    )
    project = _project(tmp_path)

    relation = _relation(project, "second-project")
    assert relation.workspace.workspace_id == "ws_exact_02"
    assert relation.workspace.root_path == str(path)
    assert relation.declared_in == "dev-pod/workspaces/"
    assert relation.relation_kind == "composed"
    assert relation.is_sovereign is True
    assert relation.binding_status == "declared"
    opened_relation = project.get_workspace("ws_exact_02")
    assert opened_relation is not None
    assert opened_relation.workspace.workspace_id == "ws_exact_02"
    assert opened_relation.workspace.root_path == str(path)

    (path / ".seif").mkdir()
    materialized = _relation(project, "second-project")
    assert materialized.binding_status == "materialized"
    assert materialized.workspace.store_path == str(path / ".seif")


def test_symlinked_store_is_not_materialization_evidence(tmp_path: Path):
    path = _simulation(tmp_path, "linked-store")
    (path / "workspace.seif.json").write_text(
        json.dumps({"workspace_id": "ws_linked_store"}), encoding="utf-8"
    )
    outside_store = tmp_path / "other-workspace" / ".seif"
    outside_store.mkdir(parents=True)
    (path / ".seif").symlink_to(outside_store, target_is_directory=True)

    relation = _relation(_project(tmp_path), "linked-store")

    assert relation.workspace.workspace_id == "ws_linked_store"
    assert relation.binding_status == "declared"
    assert relation.workspace.store_path is None


def test_symlinked_identity_marker_is_unknown(tmp_path: Path):
    path = _simulation(tmp_path, "linked-marker")
    outside_marker = tmp_path / "other-workspace" / "workspace.seif.json"
    outside_marker.parent.mkdir(parents=True)
    outside_marker.write_text(
        json.dumps({"workspace_id": "ws_outside_marker"}), encoding="utf-8"
    )
    (path / "workspace.seif.json").symlink_to(outside_marker)

    relation = _relation(_project(tmp_path), "linked-marker")

    assert relation.workspace.workspace_id is None
    assert relation.is_sovereign is False
    assert relation.binding_status == "unknown"


def test_external_simulation_root_symlink_cannot_import_identity_or_store(tmp_path: Path):
    project_root = tmp_path / "project"
    project_root.mkdir()
    external = tmp_path / "external-workspace"
    external.mkdir()
    (external / "workspace.seif.json").write_text(
        json.dumps({"workspace_id": "ws_external"}), encoding="utf-8"
    )
    (external / ".seif").mkdir()
    link = project_root / "dev-pod" / "workspaces" / "external-link"
    link.parent.mkdir(parents=True)
    link.symlink_to(external, target_is_directory=True)

    relation = _relation(_project(project_root), "external-link")

    assert relation.workspace.workspace_id is None
    assert relation.is_sovereign is False
    assert relation.binding_status == "unknown"
    assert relation.workspace.store_path is None


def test_duplicate_workspace_identity_is_ambiguous_and_not_sovereign(tmp_path: Path):
    for label in ("first", "second"):
        path = _simulation(tmp_path, label)
        (path / "workspace.seif.json").write_text(
            json.dumps({"workspace_id": "ws_duplicate"}), encoding="utf-8"
        )
        (path / ".seif").mkdir()

    project = _project(tmp_path)
    matches = [
        rel for rel in project.composition().declared_workspaces
        if rel.workspace.workspace_id == "ws_duplicate"
    ]

    assert len(matches) == 2
    assert all(rel.is_sovereign is False for rel in matches)
    assert all(rel.binding_status == "unknown" for rel in matches)
    assert project.get_workspace("ws_duplicate") is None


def test_unmaterialized_project_instance_does_not_invent_pending_identity(tmp_path: Path):
    instance = tmp_path / ".seif" / "instances" / "first-run"
    instance.mkdir(parents=True)
    (instance / "seif-project.json").write_text(
        json.dumps({"workspaces": [{"key": "helper", "title": "Helper", "generate_on_first_start": True}]}),
        encoding="utf-8",
    )
    project = _project(tmp_path)

    relation = next(
        rel for rel in project.composition().declared_workspaces
        if rel.workspace.name == "Helper"
    )

    assert relation.workspace.workspace_id is None
    assert relation.is_sovereign is False
    assert relation.binding_status == "unavailable"
    assert relation.workspace.root_path == "pending:first-run"
    assert project.get_workspace("pending-first-run-helper") is None


def test_declared_instance_identity_is_not_marked_materialized_without_store(tmp_path: Path):
    instance = tmp_path / ".seif" / "instances" / "first-run"
    instance.mkdir(parents=True)
    (instance / "seif-project.json").write_text(
        json.dumps({"workspaces": [{"key": "helper", "title": "Helper", "workspace_id": "ws_helper_exact"}]}),
        encoding="utf-8",
    )
    project = _project(tmp_path)

    relation = next(
        rel for rel in project.composition().declared_workspaces
        if rel.workspace.name == "Helper"
    )

    assert relation.workspace.workspace_id == "ws_helper_exact"
    assert relation.is_sovereign is True
    assert relation.binding_status == "declared"
    assert relation.workspace.store_path is None


def test_removing_discovery_link_does_not_touch_workspace_marker_or_store(tmp_path: Path):
    workspace = tmp_path / "sovereign-workspace"
    workspace.mkdir()
    marker = workspace / "workspace.seif.json"
    marker.write_text(json.dumps({"workspace_id": "ws_detached_01"}), encoding="utf-8")
    store = workspace / ".seif"
    store.mkdir()
    store_file = store / "sentinel"
    store_file.write_text("preserve", encoding="utf-8")

    link = tmp_path / "dev-pod" / "workspaces" / "simulation-label"
    link.parent.mkdir(parents=True)
    link.symlink_to(workspace, target_is_directory=True)
    project = _project(tmp_path)
    assert project.get_workspace("ws_detached_01") is not None
    marker_before = marker.read_bytes()
    store_before = store_file.read_bytes()

    link.unlink()  # remove only the project-local relation/location hint

    assert project.get_workspace("ws_detached_01") is None
    assert marker.read_bytes() == marker_before
    assert store_file.read_bytes() == store_before


def test_project_composition_guide_documents_explicit_identity_and_store_separation():
    guide = Path(__file__).parents[1] / "docs" / "15-workspace-composition-association.md"
    text = " ".join(guide.read_text(encoding="utf-8").split())

    for required in (
        "seif init dev-pod/workspaces/<label>",
        "workspace.seif.json",
        "workspace_id",
        "own `.seif/` Store",
        "does not grant access",
        "unknown",
    ):
        assert required in text, f"composition association guide is missing {required!r}"
