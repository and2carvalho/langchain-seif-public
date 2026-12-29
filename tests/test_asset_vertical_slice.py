"""Tests for the Asset vertical slice (G3.2) of the Environment Object Model."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from langchain_seif.seif_editor import (
    CliResult,
    Project,
    ResourceRef,
    SeifCommandError,
    SeifRunner,
)

SYNTHETIC_WORKSPACE_ID = "ws_synthetic_0001"
SYNTHETIC_ASSET_ID = "sample-observer"


class _FakeAssetRunner(SeifRunner):
    """Minimal read-only runner returning canonical responses for a synthetic workspace."""

    def __init__(self, workspace_root: Path, asset_path: Path) -> None:
        self.workspace_root = workspace_root.resolve()
        self.asset_path = asset_path.resolve()

    def run(
        self,
        args: list[str],
        *,
        cwd: Path | None = None,
        check: bool = True,
        timeout_s: float = 15.0,
        env_extra: dict[str, str] | None = None,
    ) -> CliResult:
        if args[:3] == ["workspace", "describe", "--json"]:
            payload: dict[str, Any] = {
                "name": "synthetic-lab",
                "workspace_id": SYNTHETIC_WORKSPACE_ID,
                "root": str(self.workspace_root),
                "store": str(self.workspace_root / ".seif"),
                "current": False,
                "binding": "local-registry",
                "currentness": "KNOWN",
            }
            return CliResult(argv=tuple(args), returncode=0, stdout=json.dumps(payload), stderr="")
        if args[:2] == ["artifact", "read"] and len(args) >= 3 and Path(args[2]).resolve() == self.asset_path:
            payload = {
                "frontmatter": {
                    "protocol": "SEIF-SKILL-v1",
                    "module_id": f"skill-{SYNTHETIC_ASSET_ID}",
                    "classification": "INTERNAL",
                },
                "body": {
                    "asset_id": SYNTHETIC_ASSET_ID,
                    "workspace_id": SYNTHETIC_WORKSPACE_ID,
                    "_amendments": [{"event": "imported", "expected_revision": 0}],
                },
                "asset": {
                    "asset_id": SYNTHETIC_ASSET_ID,
                    "workspace_id": SYNTHETIC_WORKSPACE_ID,
                    "protocol": "SEIF-SKILL-v1",
                    "revision": 1,
                    "latest": "sha256:" + "a" * 64,
                    "versions": [{"version_digest": "sha256:" + "a" * 64, "latest": True, "revoked": False}],
                    "labels": [],
                    "history": [{"position": 1, "event": {"event": "imported"}}],
                },
                "ok": True,
                "path": f".seif/assets/items/{SYNTHETIC_ASSET_ID}.seif",
            }
            return CliResult(argv=tuple(args), returncode=0, stdout=json.dumps(payload), stderr="")
        raise SeifCommandError(f"No canned response for {args}", argv=args)


@pytest.fixture
def asset_project(tmp_path: Path) -> Project:
    """Create a host-neutral synthetic workspace containing one governed asset envelope."""
    asset_path = tmp_path / ".seif" / "assets" / "items" / f"{SYNTHETIC_ASSET_ID}.seif"
    asset_path.parent.mkdir(parents=True, exist_ok=True)
    asset_path.write_text("# synthetic governed asset fixture\n", encoding="utf-8")
    (tmp_path / "workspace.seif.json").write_text(
        json.dumps({"workspace_id": SYNTHETIC_WORKSPACE_ID, "name": "synthetic-lab"}),
        encoding="utf-8",
    )
    return Project.open(tmp_path, runner=_FakeAssetRunner(tmp_path, asset_path))


class TestAssetVerticalSlice:
    """Tests for the Asset vertical slice using a synthetic governed asset fixture."""

    def test_sunflower_asset_discovery(self, asset_project: Project) -> None:
        """Discover the synthetic asset via ProjectResources.assets()."""
        assets = asset_project.resources.assets()
        assert len(assets) >= 1

        matched_refs = [r for r in assets if r.resource_id == SYNTHETIC_ASSET_ID]
        assert len(matched_refs) == 1
        asset_ref = matched_refs[0]

        assert asset_ref.kind == "asset"
        assert asset_ref.workspace_id == SYNTHETIC_WORKSPACE_ID
        assert asset_ref.resource_id == SYNTHETIC_ASSET_ID
        assert str(asset_ref) == f"seif-asset://{SYNTHETIC_WORKSPACE_ID}/{SYNTHETIC_ASSET_ID}"

    def test_sunflower_asset_inspection_declared(self, asset_project: Project) -> None:
        """Inspect the synthetic asset declared state."""
        ref = ResourceRef(
            workspace_id=SYNTHETIC_WORKSPACE_ID,
            resource_id=SYNTHETIC_ASSET_ID,
            kind="asset",
        )

        inspection = asset_project.resources.inspect_resource(ref)

        assert inspection.declared is not None
        assert inspection.declared["asset_id"] == SYNTHETIC_ASSET_ID
        assert inspection.declared["workspace_id"] == SYNTHETIC_WORKSPACE_ID

    def test_sunflower_asset_inspection_observed(self, asset_project: Project) -> None:
        """Inspect the synthetic asset observed state via canonical artifact read."""
        ref = ResourceRef(
            workspace_id=SYNTHETIC_WORKSPACE_ID,
            resource_id=SYNTHETIC_ASSET_ID,
            kind="asset",
        )

        inspection = asset_project.resources.inspect_resource(ref)

        assert inspection.observed is not None
        assert inspection.observed["artifact_read"] is True
        assert inspection.observed["provenance"] == "artifact_read"
        assert inspection.observed["record_read_at"]

    def test_sunflower_asset_resolution(self, asset_project: Project) -> None:
        """Resolve the synthetic asset via canonical artifact read."""
        ref = ResourceRef(
            workspace_id=SYNTHETIC_WORKSPACE_ID,
            resource_id=SYNTHETIC_ASSET_ID,
            kind="asset",
        )

        resolved = asset_project.resources.resolve_resource(ref)

        assert isinstance(resolved, dict)
        assert resolved.get("asset_id") == SYNTHETIC_ASSET_ID
        assert resolved.get("workspace_id") == SYNTHETIC_WORKSPACE_ID
        assert "_amendments" in resolved

    def test_resource_ref_parsing_and_formatting(self) -> None:
        """Test ResourceRef parsing and formatting for different kinds."""
        # Asset reference
        asset_ref = ResourceRef(
            workspace_id="ws_123",
            resource_id="my-skill",
            kind="asset",
        )
        assert str(asset_ref) == "seif-asset://ws_123/my-skill"
        parsed = ResourceRef.parse(str(asset_ref))
        assert parsed == asset_ref

        # Context project reference (Go ContextResourceRef format)
        ctx_ref = ResourceRef(
            workspace_id="ws_123",
            resource_id="my-project",
            kind="context_project",
        )
        assert str(ctx_ref) == "context-resource/v0:ws_123:my-project"
        parsed = ResourceRef.parse(str(ctx_ref))
        assert parsed == ctx_ref

        # Design memo reference
        memo_ref = ResourceRef(
            workspace_id="ws_123",
            resource_id="DESIGN-MEMO-2026-01-01-test",
            kind="design_memo",
        )
        assert str(memo_ref) == "seif-memo://ws_123/DESIGN-MEMO-2026-01-01-test"
        parsed = ResourceRef.parse(str(memo_ref))
        assert parsed == memo_ref

    def test_resource_inspection_consistency(self) -> None:
        """Test ResourceInspection consistency property."""
        from langchain_seif.seif_editor import ResourceInspection, ResourceRef

        ref = ResourceRef(
            workspace_id="ws_123",
            resource_id="test",
            kind="asset",
        )

        # Inconsistent: only declared
        inspection = ResourceInspection(
            ref=ref,
            declared={"asset_id": "test"},
            effective=None,
            observed=None,
            provenance={},
            last_checked="2026-01-01T00:00:00Z",
        )
        assert not inspection.is_consistent

        # Consistent: all three present
        inspection = ResourceInspection(
            ref=ref,
            declared={"asset_id": "test"},
            effective={"asset_id": "test"},
            observed={"asset_id": "test"},
            provenance={},
            last_checked="2026-01-01T00:00:00Z",
        )
        assert inspection.is_consistent


class TestAssetAuthorityAndIsolation:
    """Tests for asset authority and isolation."""

    def test_asset_resolution_respects_workspace_boundary(self, asset_project: Project) -> None:
        """Asset resolution should fail for wrong workspace."""
        ref = ResourceRef(
            workspace_id="ws_wrong_workspace",
            resource_id=SYNTHETIC_ASSET_ID,
            kind="asset",
        )

        with pytest.raises(ValueError, match="workspace_id.*!= project"):
            asset_project.resources.resolve_resource(ref)

    def test_asset_not_found_returns_error(self, asset_project: Project) -> None:
        """Non-existent asset should raise KeyError."""
        ref = ResourceRef(
            workspace_id=SYNTHETIC_WORKSPACE_ID,
            resource_id="non-existent-asset",
            kind="asset",
        )

        with pytest.raises(KeyError, match="not found"):
            asset_project.resources.resolve_resource(ref)

    def test_inspection_preserves_provenance(self, asset_project: Project) -> None:
        """Inspection should record provenance correctly."""
        ref = ResourceRef(
            workspace_id=SYNTHETIC_WORKSPACE_ID,
            resource_id=SYNTHETIC_ASSET_ID,
            kind="asset",
        )

        inspection = asset_project.resources.inspect_resource(ref)

        assert inspection.provenance["method"] == "artifact_read"
        assert inspection.provenance["workspace_id"] == SYNTHETIC_WORKSPACE_ID
        assert inspection.last_checked is not None


class TestResourceRefRoundtrip:
    """Test ResourceRef parsing and formatting roundtrip."""

    @pytest.mark.parametrize("ref_str", [
        "seif-asset://ws_123/my-asset",
        "context-resource/v0:ws_123:my-project",
        "seif-memo://ws_123/DESIGN-MEMO-2026-01-01-test",
        "seif-resource://ws_123/service/my-service",
    ])
    def test_resource_ref_roundtrip(self, ref_str: str) -> None:
        """Test ResourceRef parse/format roundtrip."""
        parsed = ResourceRef.parse(ref_str)
        formatted = str(parsed)
        # Note: formatting may differ slightly from input but should be valid
        reparsed = ResourceRef.parse(formatted)
        assert reparsed.workspace_id == parsed.workspace_id
        assert reparsed.resource_id == parsed.resource_id
        assert reparsed.kind == parsed.kind


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
