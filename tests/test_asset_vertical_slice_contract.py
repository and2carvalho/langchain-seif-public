"""Contract-driven tests for Asset vertical slice: governed asset → canonical query → SDK → Editor → evidence.

These tests verify SEIF contracts and invariants, not just current behavior.
"""

from __future__ import annotations

import atexit
import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from langchain_seif.seif_editor import (
    Asset,
    AssetInspection,
    ContextResourceRef,
    ContextProjectRef,
    Project,
    SeifCommandError,
    SeifRunner,
    CliResult,
    get_runner,
    parse_context_resource_ref,
    parse_context_project_ref,
    format_context_resource_ref,
)
from langchain_seif.seif_editor._cli import SubprocessSeifRunner


# ============================================================================
# FIXTURES AND HELPERS
# ============================================================================


import warnings


def _configured_workspace() -> Path | None:
    """Return an explicitly configured external workspace, if present."""
    raw = os.environ.get("SEIF_SUNFLOWER_WORKSPACE")
    if not raw:
        return None
    candidate = Path(raw).expanduser().resolve()
    if not candidate.is_dir():
        warnings.warn(
            f"SEIF_SUNFLOWER_WORKSPACE is set but directory does not exist: {candidate}",
            stacklevel=2,
        )
        return None
    return candidate


def _external_repo(env_var: str, sibling_name: str) -> Path | None:
    """Find an external repository checkout by env var or sibling directory."""
    configured = os.environ.get(env_var)
    if configured:
        candidate = Path(configured).expanduser()
        if not candidate.is_dir():
            warnings.warn(
                f"{env_var} is set but directory does not exist: {candidate}",
                stacklevel=2,
            )
            return None
        candidates = [candidate]
    else:
        candidates = [parent / sibling_name for parent in Path(__file__).resolve().parents[1].parents]
    for candidate in candidates:
        if not candidate.is_dir():
            continue
        result = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            cwd=candidate,
            check=False,
        )
        if result.returncode == 0:
            return Path(result.stdout.strip())
    return None


SYNTHETIC_WORKSPACE_ID = "ws_synthetic_contract_01"
SYNTHETIC_WORKSPACE_NAME = "synthetic-lab"


def _init_synthetic_workspace() -> Path:
    tmpdir = tempfile.TemporaryDirectory(prefix="seif-asset-contract-")
    atexit.register(tmpdir.cleanup)
    root = Path(tmpdir.name).resolve()
    asset_path = root / ".seif" / "assets" / "items" / "sunflower-observer.seif"
    asset_path.parent.mkdir(parents=True, exist_ok=True)
    asset_path.write_text("# synthetic governed asset fixture\n", encoding="utf-8")
    decision_path = root / ".seif" / "modules" / "decisions" / "synthetic-decision.seif"
    decision_path.parent.mkdir(parents=True, exist_ok=True)
    decision_path.write_text("# synthetic governed decision fixture\n", encoding="utf-8")
    (root / "workspace.seif.json").write_text(
        json.dumps({"workspace_id": SYNTHETIC_WORKSPACE_ID, "name": SYNTHETIC_WORKSPACE_NAME}),
        encoding="utf-8",
    )
    return root


def _load_workspace_identity(workspace: Path) -> tuple[str, str]:
    manifest = workspace / "workspace.seif.json"
    if manifest.is_file():
        data = json.loads(manifest.read_text(encoding="utf-8"))
        ws_id = str(data.get("workspace_id") or "").strip()
        ws_name = str(data.get("name") or workspace.name).strip()
        if ws_id:
            return ws_id, ws_name
    return SYNTHETIC_WORKSPACE_ID, SYNTHETIC_WORKSPACE_NAME


REAL_SUNFLOWER_WORKSPACE = _configured_workspace()
SUNFLOWER_WORKSPACE = REAL_SUNFLOWER_WORKSPACE or _init_synthetic_workspace()
SUNFLOWER_ASSET_PATH = SUNFLOWER_WORKSPACE / ".seif" / "assets" / "items" / "sunflower-observer.seif"
WORKSPACE_ID, WORKSPACE_NAME = (
    _load_workspace_identity(REAL_SUNFLOWER_WORKSPACE)
    if REAL_SUNFLOWER_WORKSPACE is not None
    else (SYNTHETIC_WORKSPACE_ID, SYNTHETIC_WORKSPACE_NAME)
)


def _seif_cli_binary() -> Path | None:
    raw = os.environ.get("SEIF_CLI_BINARY")
    if not raw:
        return None
    return Path(raw).expanduser()


def _real_seif_cli_available() -> bool:
    binary = _seif_cli_binary()
    return binary is not None and binary.is_file() and os.access(binary, os.X_OK)


def _real_seif_artifact_read(asset_path: Path) -> dict[str, Any]:
    """Call real `seif artifact read --json` and return parsed result."""
    seif_bin = _seif_cli_binary()
    if seif_bin is None or not _real_seif_cli_available():
        pytest.skip("real seif CLI executable is not configured")
    result = subprocess.run(
        [str(seif_bin), "artifact", "read", str(asset_path), "--json"],
        capture_output=True,
        text=True,
        cwd=SUNFLOWER_WORKSPACE,
    )
    if result.returncode != 0:
        raise RuntimeError(f"seif artifact read failed: {result.stderr}")
    return json.loads(result.stdout)


class FakeSeifRunner(SeifRunner):
    """Controlled runner that records calls and returns canned responses.

    The test fixture keys use the CLI command format WITHOUT the "seif" binary prefix,
    e.g., ("workspace", "describe", "--json", "/path") not ("seif", "workspace", ...).
    """

    def __init__(self, responses: dict[tuple[str, ...], CliResult]):
        # Normalize keys: resolve paths for workspace describe, artifact read
        self.responses = {}
        for k, v in responses.items():
            normalized_k = self._normalize_fixture_key(k)
            self.responses[normalized_k] = v
        self.calls: list[tuple[list[str], dict]] = []

    def _normalize_fixture_key(self, key: tuple[str, ...]) -> tuple[str, ...]:
        """Normalize fixture keys: resolve paths."""
        args = list(key)
        # Now normalize paths
        if len(args) >= 3 and args[:3] == ("workspace", "describe", "--json"):
            try:
                args[3] = str(Path(args[3]).resolve())
            except Exception:
                pass
        elif len(args) >= 3 and args[0] == "artifact" and args[1] == "read":
            # Find path argument
            for i, arg in enumerate(args):
                if not arg.startswith("-") and arg not in ("artifact", "read"):
                    try:
                        args[i] = str(Path(arg).resolve())
                    except Exception:
                        pass
                    break
        return tuple(args)

    def _normalize_key(self, key: tuple[str, ...]) -> tuple[str, ...]:
        """Normalize path arguments to absolute resolved paths."""
        args = list(key)
        if len(args) >= 3 and args[:3] == ("workspace", "describe", "--json"):
            # Normalize workspace path
            try:
                args[3] = str(Path(args[3]).resolve())
            except Exception:
                pass
        elif len(args) >= 3 and args[0] == "artifact" and args[1] == "read":
            # Find path argument
            for i, arg in enumerate(args):
                if not arg.startswith("-") and arg not in ("artifact", "read"):
                    try:
                        args[i] = str(Path(arg).resolve())
                    except Exception:
                        pass
                    break
        return tuple(args)

    def run(
        self,
        args: list[str],
        *,
        cwd: Path | None = None,
        check: bool = True,
        timeout_s: float = 15.0,
        env_extra: dict[str, str] | None = None,
    ) -> CliResult:
        self.calls.append((args, {"cwd": cwd, "check": check, "env_extra": env_extra}))
        key = self._normalize_key(tuple(args))
        if key not in self.responses:
            raise SeifCommandError(f"No canned response for {args} (normalized: {key})", argv=args)
        return self.responses[key]


def _artifact_read_response(with_labels: bool = False) -> CliResult:
    """Canonical artifact read response for sunflower-observer."""
    labels = []
    if with_labels:
        labels = [{
            "environment": "live",
            "label": "production",
            "version_digest": "sha256:a80e937767cc68ca1d115b4a46c9293b2862c1e25b302104c8896cec150e7ec6",
            "decision_ref": "decision-2026-12-08-promote",
            "decision_revision": "sha256:abc123",
            "ratified_by": "owner",
            "ratified_at": "2026-12-08T16:00:00Z",
            "approval_assurance": "signed",
            "dependencies": [],
            "active": True,
            "reason": None,
            "action": "promote",
            "event_id": "amend-001-grant",
        }]

    payload = {
        "frontmatter": {
            "protocol": "SEIF-SKILL-v1",
            "module_id": "skill-sunflower-observer",
            "classification": "INTERNAL",
            "instruction": "Read this asset record as administrative metadata.",
        },
        "body": {
            "_amendments": [
                {
                    "actor": "dyan",
                    "at": "2026-12-08T15:13:30Z",
                    "cycle_ref": None,
                    "declared_author": None,
                    "declared_license": "MIT",
                    "event": "imported",
                    "event_id": "imported-4b43f50671aa4c3fe8ae78a95c7c0222",
                    "expected_revision": 0,
                    "source": {
                        "adapter": "agent-skills-dir/1",
                        "capture_digest": "sha256:1e61eecb43240c1ede000874eb785846ce2b25f59642563b4637b655d179fc6d",
                        "locator": {
                            "location": "workspace:skills/sunflower-observer",
                            "root_name": "sunflower-observer",
                        },
                        "observed_labels": [],
                        "revision": "sha256:a80e937767cc68ca1d115b4a46c9293b2862c1e25b302104c8896cec150e7ec6",
                    },
                    "version_digest": "sha256:a80e937767cc68ca1d115b4a46c9293b2862c1e25b302104c8896cec150e7ec6",
                }
            ],
            "asset_id": "sunflower-observer",
            "image": WORKSPACE_NAME,
            "workspace_id": WORKSPACE_ID,
        },
        "asset": {
            "asset_id": "sunflower-observer",
            "workspace_id": WORKSPACE_ID,
            "protocol": "SEIF-SKILL-v1",
            "revision": 1,
            "latest": "sha256:a80e937767cc68ca1d115b4a46c9293b2862c1e25b302104c8896cec150e7ec6",
            "versions": [
                {
                    "version_digest": "sha256:a80e937767cc68ca1d115b4a46c9293b2862c1e25b302104c8896cec150e7ec6",
                    "captures": ["sha256:1e61eecb43240c1ede000874eb785846ce2b25f59642563b4637b655d179fc6d"],
                    "latest": True,
                    "revoked": False,
                    "supersedes": [],
                    "superseded_by": [],
                    "dependencies": [],
                    "reviews": [],
                }
            ],
            "labels": labels,
            "history": [
                {
                    "position": 1,
                    "event": {
                        "actor": "dyan",
                        "at": "2026-12-08T15:13:30Z",
                        "cycle_ref": None,
                        "declared_author": None,
                        "declared_license": "MIT",
                        "event": "imported",
                        "event_id": "imported-4b43f50671aa4c3fe8ae78a95c7c0222",
                        "expected_revision": 0,
                        "source": {
                            "adapter": "agent-skills-dir/1",
                            "capture_digest": "sha256:1e61eecb43240c1ede000874eb785846ce2b25f59642563b4637b655d179fc6d",
                            "locator": {
                                "location": "workspace:skills/sunflower-observer",
                                "root_name": "sunflower-observer",
                            },
                            "observed_labels": [],
                            "revision": "sha256:a80e937767cc68ca1d115b4a46c9293b2862c1e25b302104c8896cec150e7ec6",
                        },
                        "version_digest": "sha256:a80e937767cc68ca1d115b4a46c9293b2862c1e25b302104c8896cec150e7ec6",
                    }
                }
            ],
        },
        "ok": True,
        "path": ".seif/assets/items/sunflower-observer.seif",
    }
    return CliResult(
        argv=("artifact", "read", str(SUNFLOWER_ASSET_PATH.resolve()), "--json"),
        returncode=0,
        stdout=json.dumps(payload),
        stderr="",
    )


def _workspace_describe_response() -> CliResult:
    payload = {
        "name": WORKSPACE_NAME,
        "workspace_id": WORKSPACE_ID,
        "root": str(SUNFLOWER_WORKSPACE),
        "store": str(SUNFLOWER_WORKSPACE / ".seif"),
        "current": False,
        "binding": "local-registry",
        "currentness": "KNOWN",
    }
    return CliResult(
        argv=("workspace", "describe", "--json", str(SUNFLOWER_WORKSPACE.resolve())),
        returncode=0,
        stdout=json.dumps(payload),
        stderr="",
    )


# ============================================================================
# BASELINE VERIFICATION
# ============================================================================

def _seif_cli_repo() -> Path | None:
    """Find the CLI checkout from explicit config or as a sibling repository."""
    return _external_repo("SEIF_CLI_REPO", "seif-cli")


def test_baseline_revisions():
    """Verify baseline revisions for traceability when external checkouts exist."""
    seif_editor_repo = _external_repo("SEIF_EDITOR_REPO", "seif-editor")
    seif_cli_repo = _seif_cli_repo()
    sunflower_repo = REAL_SUNFLOWER_WORKSPACE
    if seif_editor_repo is None or seif_cli_repo is None or sunflower_repo is None:
        pytest.skip(
            "external baseline checkouts unavailable; set SEIF_EDITOR_REPO, "
            "SEIF_CLI_REPO, and SEIF_SUNFLOWER_WORKSPACE to run"
        )

    # seif-editor revision
    result = subprocess.run(
        ["git", "log", "-1", "--format=%H %s"],
        capture_output=True,
        text=True,
        cwd=seif_editor_repo,
    )
    seif_editor_rev = result.stdout.strip()
    assert seif_editor_rev, "seif-editor revision not found"
    print(f"seif-editor: {seif_editor_rev}")

    # langchain-seif revision
    result = subprocess.run(
        ["git", "log", "-1", "--format=%H %s"],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
    )
    langchain_seif_rev = result.stdout.strip()
    assert langchain_seif_rev, "langchain-seif revision not found"
    print(f"langchain-seif: {langchain_seif_rev}")

    # seif-cli revision
    result = subprocess.run(
        ["git", "log", "-1", "--format=%H %s"],
        capture_output=True,
        text=True,
        cwd=seif_cli_repo,
    )
    seif_cli_rev = result.stdout.strip()
    assert seif_cli_rev, "seif-cli revision not found"
    print(f"seif-cli: {seif_cli_rev}")

    # configured asset workspace revision
    result = subprocess.run(
        ["git", "log", "-1", "--format=%H %s"],
        capture_output=True,
        text=True,
        cwd=sunflower_repo,
    )
    sunflower_rev = result.stdout.strip()
    assert sunflower_rev, "configured asset workspace revision not found"
    print(f"asset-workspace: {sunflower_rev}")

    # Verify this checkout descends from a valid G3.2 baseline.
    valid_baselines = ["c2627ba", "37accdc", "b80e04c", "ee7daae", "316dca3", "9ada393"]
    valid_ancestry = any(
        subprocess.run(
            ["git", "merge-base", "--is-ancestor", baseline, "HEAD"],
            capture_output=True,
            cwd=Path(__file__).resolve().parents[1],
            check=False,
        ).returncode == 0
        for baseline in valid_baselines
    )
    assert valid_ancestry, f"Expected a descendant of a valid G3.2 baseline, got {langchain_seif_rev}"


def test_sunflower_workspace_state():
    """Verify real external workspace state and asset existence when configured."""
    if REAL_SUNFLOWER_WORKSPACE is None:
        pytest.skip("SEIF_SUNFLOWER_WORKSPACE is not configured")
    assert SUNFLOWER_WORKSPACE.exists(), "Configured asset workspace not found"
    assert SUNFLOWER_ASSET_PATH.exists(), "sunflower-observer asset not found"
    assert (SUNFLOWER_WORKSPACE / "workspace.seif.json").exists(), "workspace.seif.json not found"

    # Verify workspace_id matches loaded manifest
    workspace_json = json.loads((SUNFLOWER_WORKSPACE / "workspace.seif.json").read_text())
    assert workspace_json["workspace_id"] == WORKSPACE_ID


def test_real_artifact_read_contract():
    """Verify the canonical artifact read contract with real CLI."""
    if REAL_SUNFLOWER_WORKSPACE is None or not _real_seif_cli_available():
        pytest.skip("real seif CLI executable or SEIF_SUNFLOWER_WORKSPACE is not configured")

    result = _real_seif_artifact_read(SUNFLOWER_ASSET_PATH)

    # Contract: response MUST contain frontmatter, body, asset
    assert "frontmatter" in result, "Missing frontmatter in artifact read response"
    assert "body" in result, "Missing body in artifact read response"
    assert "asset" in result, "Missing asset (governed view) in artifact read response"

    # frontmatter contract
    fm = result["frontmatter"]
    assert fm["protocol"] == "SEIF-SKILL-v1"
    assert fm["module_id"] == "skill-sunflower-observer"
    assert fm["classification"] == "INTERNAL"

    # body contract (raw envelope)
    body = result["body"]
    assert "_amendments" in body
    assert body["asset_id"] == "sunflower-observer"
    assert body["workspace_id"] == WORKSPACE_ID

    # asset contract (replayed governed view)
    asset = result["asset"]
    assert asset["asset_id"] == "sunflower-observer"
    assert asset["workspace_id"] == WORKSPACE_ID
    assert asset["protocol"] == "SEIF-SKILL-v1"
    assert asset["revision"] == 1
    assert "versions" in asset
    assert "labels" in asset
    assert "history" in asset
    assert len(asset["versions"]) == 1
    assert asset["versions"][0]["version_digest"] == "sha256:a80e937767cc68ca1d115b4a46c9293b2862c1e25b302104c8896cec150e7ec6"


# ============================================================================
# R1 — Estado governado descartado
# ============================================================================

def test_R1_artifact_read_preserves_governed_view():
    """R1: resolve_asset must preserve asset (governed view), not just return body.

    The CLI returns frontmatter, body, AND asset (replayed governed view).
    Current implementation may discard 'asset' and only return 'body'.
    """
    runner = FakeSeifRunner({
        ("workspace", "describe", "--json", str(SUNFLOWER_WORKSPACE)): _workspace_describe_response(),
        ("artifact", "read", str(SUNFLOWER_ASSET_PATH), "--json"): _artifact_read_response(),
    })

    project = Project.open(SUNFLOWER_WORKSPACE, runner=runner)

    # This method should exist and return the full canonical response
    if not hasattr(project, "resolve_asset"):
        pytest.fail("R1 RED: Project.resolve_asset() method does not exist")

    result = project.resolve_asset(str(SUNFLOWER_ASSET_PATH))

    # The result MUST contain all three canonical fields
    assert "frontmatter" in result, "R1 RED: frontmatter missing from resolve_asset result"
    assert "body" in result, "R1 RED: body missing from resolve_asset result"
    assert "asset" in result, "R1 RED: asset (governed view) missing from resolve_asset result"

    # asset must be the replayed governed view, not just _amendments
    asset = result["asset"]
    assert asset["asset_id"] == "sunflower-observer"
    assert asset["workspace_id"] == WORKSPACE_ID
    assert asset["protocol"] == "SEIF-SKILL-v1"
    assert asset["revision"] == 1
    assert "versions" in asset
    assert "labels" in asset
    assert "history" in asset


def test_R1_asset_governed_view_contains_replay_evidence():
    """R1: The asset view must contain replay evidence (versions, labels, history)."""
    runner = FakeSeifRunner({
        ("workspace", "describe", "--json", str(SUNFLOWER_WORKSPACE)): _workspace_describe_response(),
        ("artifact", "read", str(SUNFLOWER_ASSET_PATH), "--json"): _artifact_read_response(),
    })

    project = Project.open(SUNFLOWER_WORKSPACE, runner=runner)

    if not hasattr(project, "resolve_asset"):
        pytest.fail("R1 RED: Project.resolve_asset() method does not exist")

    result = project.resolve_asset(str(SUNFLOWER_ASSET_PATH))
    asset = result["asset"]

    # Verify replay evidence is preserved
    assert len(asset["versions"]) == 1
    v = asset["versions"][0]
    assert v["version_digest"] == "sha256:a80e937767cc68ca1d115b4a46c9293b2862c1e25b302104c8896cec150e7ec6"
    assert v["latest"] is True
    assert v["revoked"] is False
    assert "captures" in v
    assert "reviews" in v

    assert "labels" in asset
    assert "history" in asset
    assert len(asset["history"]) == 1
    h = asset["history"][0]
    assert h["position"] == 1
    assert h["event"]["event"] == "imported"
    assert "event_id" in h["event"]


# ============================================================================
# R2 — Effective artificial
# ============================================================================

def test_R2_effective_not_assumed_from_declared():
    """R2: Effective state must not be assumed equal to declared.

    Effective must come from canonical source (artifact read asset view).
    """
    runner = FakeSeifRunner({
        ("workspace", "describe", "--json", str(SUNFLOWER_WORKSPACE)): _workspace_describe_response(),
        ("artifact", "read", str(SUNFLOWER_ASSET_PATH), "--json"): _artifact_read_response(),
    })

    project = Project.open(SUNFLOWER_WORKSPACE, runner=runner)

    # Inspect effective state via canonical query
    if not hasattr(project, "inspect_asset"):
        pytest.fail("R2 RED: Project.inspect_asset() method does not exist")

    result = project.inspect_asset(str(SUNFLOWER_ASSET_PATH))

    # Must distinguish declared vs effective
    assert result.declared is not None, "R2 RED: declared missing from inspect_asset"
    assert hasattr(result, "effective"), "R2 RED: effective missing from inspect_asset"

    # Effective must be UNKNOWN or canonical equivalent when no resolution proven
    effective = result.effective
    if effective is not None:
        # If effective exists, it must come from canonical source
        assert "versions" in effective or "asset_id" in effective, \
            "R2 RED: effective must be canonical asset view or UNKNOWN"


def test_R2_effective_preserves_unknown_when_no_resolution():
    """R2: When no effective resolution proven, preserve UNKNOWN."""
    # Create a response where asset has no labels (not promoted/effective)
    response = _artifact_read_response(with_labels=False)

    runner = FakeSeifRunner({
        ("workspace", "describe", "--json", str(SUNFLOWER_WORKSPACE)): _workspace_describe_response(),
        ("artifact", "read", str(SUNFLOWER_ASSET_PATH), "--json"): response,
    })

    project = Project.open(SUNFLOWER_WORKSPACE, runner=runner)

    if not hasattr(project, "inspect_asset"):
        pytest.fail("R2 RED: Project.inspect_asset() method does not exist")

    result = project.inspect_asset(str(SUNFLOWER_ASSET_PATH))

    effective = result.effective
    # Effective should be None/UNKNOWN when no labels/resolution
    assert effective is None or effective == {}, \
        f"R2 RED: effective should be None/UNKNOWN when no resolution, got {effective}"


def test_R2_effective_from_canonical_when_legitimate():
    """R2: When legitimate effective view exists, return it from canonical source."""
    # Create response with labels (promoted/effective)
    response = _artifact_read_response(with_labels=True)

    runner = FakeSeifRunner({
        ("workspace", "describe", "--json", str(SUNFLOWER_WORKSPACE)): _workspace_describe_response(),
        ("artifact", "read", str(SUNFLOWER_ASSET_PATH), "--json"): response,
    })

    project = Project.open(SUNFLOWER_WORKSPACE, runner=runner)

    if not hasattr(project, "inspect_asset"):
        pytest.fail("R2 RED: Project.inspect_asset() method does not exist")

    result = project.inspect_asset(str(SUNFLOWER_ASSET_PATH))

    effective = result.effective
    assert effective is not None, "R2 RED: effective should be present when labels exist"
    assert effective.get("environment") == "live"
    assert effective.get("label") == "production"
    assert effective.get("active") is True  # CLI's Resolved.Active field
    assert effective.get("approval_assurance") == "signed"
    assert effective.get("decision_ref") == "decision-2026-12-08-promote"
    assert "dependencies" in effective


def test_R2_effective_includes_active_and_reason():
    """R2: Effective must include CLI's Resolved.Active and Reason fields."""
    response = _artifact_read_response(with_labels=True)

    runner = FakeSeifRunner({
        ("workspace", "describe", "--json", str(SUNFLOWER_WORKSPACE)): _workspace_describe_response(),
        ("artifact", "read", str(SUNFLOWER_ASSET_PATH), "--json"): response,
    })

    project = Project.open(SUNFLOWER_WORKSPACE, runner=runner)

    result = project.inspect_asset(str(SUNFLOWER_ASSET_PATH))
    effective = result.effective

    # Must include active and reason from CLI's Resolved struct
    assert "active" in effective, "R2 RED: effective must include 'active' field"
    assert "reason" in effective, "R2 RED: effective must include 'reason' field"
    assert "action" in effective, "R2 RED: effective must include 'action' field"
    assert "event_id" in effective, "R2 RED: effective must include 'event_id' field"


def test_R2_effective_label_inactive_by_revocation():
    """R2: Label with active=False (revoked) must NOT be considered effective."""
    # Label exists but active=False (revoked)
    response = _artifact_read_response()
    payload = json.loads(response.stdout)
    payload["asset"]["labels"] = [{
        "environment": "live",
        "label": "production",
        "version_digest": "sha256:a80e937767cc68ca1d115b4a46c9293b2862c1e25b302104c8896cec150e7ec6",
        "decision_ref": "decision-2026-12-08-promote",
        "decision_revision": "sha256:abc123",
        "ratified_by": "owner",
        "ratified_at": "2026-12-08T16:00:00Z",
        "approval_assurance": "signed",
        "dependencies": [],
        "active": False,  # Revoked!
        "reason": "revoked by decision-2026-12-09-revoke",
        "action": "promote",
        "event_id": "amend-002-revoke",
    }]
    response_inactive = CliResult(
        argv=response.argv,
        returncode=response.returncode,
        stdout=json.dumps(payload),
        stderr=response.stderr,
    )

    runner = FakeSeifRunner({
        ("workspace", "describe", "--json", str(SUNFLOWER_WORKSPACE)): _workspace_describe_response(),
        ("artifact", "read", str(SUNFLOWER_ASSET_PATH), "--json"): response_inactive,
    })

    project = Project.open(SUNFLOWER_WORKSPACE, runner=runner)
    result = project.inspect_asset(str(SUNFLOWER_ASSET_PATH))

    # Should be None because label is inactive (revoked)
    assert result.effective is None, f"R2 RED: effective should be None for revoked label, got {result.effective}"


def test_R2_effective_label_inactive_by_decision_withdrawn():
    """R2: Label with active=False (decision withdrawn) must NOT be considered effective."""
    # Label exists but active=False because decision was withdrawn
    response = _artifact_read_response()
    payload = json.loads(response.stdout)
    payload["asset"]["labels"] = [{
        "environment": "live",
        "label": "production",
        "version_digest": "sha256:a80e937767cc68ca1d115b4a46c9293b2862c1e25b302104c8896cec150e7ec6",
        "decision_ref": "decision-2026-12-08-promote",
        "decision_revision": "sha256:abc123",
        "ratified_by": "owner",
        "ratified_at": "2026-12-08T16:00:00Z",
        "approval_assurance": "signed",
        "dependencies": [],
        "active": False,  # Decision withdrawn!
        "reason": "decision withdrawn",
        "action": "promote",
        "event_id": "amend-002-revoke",
    }]
    response_inactive = CliResult(
        argv=response.argv,
        returncode=response.returncode,
        stdout=json.dumps(payload),
        stderr=response.stderr,
    )

    runner = FakeSeifRunner({
        ("workspace", "describe", "--json", str(SUNFLOWER_WORKSPACE)): _workspace_describe_response(),
        ("artifact", "read", str(SUNFLOWER_ASSET_PATH), "--json"): response_inactive,
    })

    project = Project.open(SUNFLOWER_WORKSPACE, runner=runner)
    result = project.inspect_asset(str(SUNFLOWER_ASSET_PATH))

    # Should be None because label is inactive (decision withdrawn)
    assert result.effective is None, f"R2 RED: effective should be None for withdrawn decision, got {result.effective}"


def test_R2_effective_label_ineligible_dependencies():
    """R2: Label with ineligible dependencies must NOT be considered effective."""
    # Label has active=True but dependencies ineligible
    response = _artifact_read_response()
    payload = json.loads(response.stdout)
    payload["asset"]["labels"] = [{
        "environment": "live",
        "label": "production",
        "version_digest": "sha256:a80e937767cc68ca1d115b4a46c9293b2862c1e25b302104c8896cec150e7ec6",
        "decision_ref": "decision-2026-12-08-promote",
        "decision_revision": "sha256:abc123",
        "ratified_by": "owner",
        "ratified_at": "2026-12-08T16:00:00Z",
        "approval_assurance": "signed",
        "dependencies": ["sha256:deadbeef"],  # Ineligible dependency
        "active": False,  # CLI marks as inactive due to ineligible deps
        "reason": "dependency ineligible: sha256:deadbeef",
        "action": "promote",
        "event_id": "amend-001-grant",
    }]
    response_ineligible = CliResult(
        argv=response.argv,
        returncode=response.returncode,
        stdout=json.dumps(payload),
        stderr=response.stderr,
    )

    runner = FakeSeifRunner({
        ("workspace", "describe", "--json", str(SUNFLOWER_WORKSPACE)): _workspace_describe_response(),
        ("artifact", "read", str(SUNFLOWER_ASSET_PATH), "--json"): response_ineligible,
    })

    project = Project.open(SUNFLOWER_WORKSPACE, runner=runner)
    result = project.inspect_asset(str(SUNFLOWER_ASSET_PATH))

    # Should be None because dependencies are ineligible (active=False)
    assert result.effective is None, f"R2 RED: effective should be None for ineligible dependencies, got {result.effective}"


def test_R2_effective_multiple_environments():
    """R2: Multiple environments with labels - only live/production active should be effective."""
    response = _artifact_read_response()
    payload = json.loads(response.stdout)
    payload["asset"]["labels"] = [
        {
            "environment": "staging",
            "label": "production",
            "version_digest": "sha256:a80e937767cc68ca1d115b4a46c9293b2862c1e25b302104c8896cec150e7ec6",
            "decision_ref": "decision-2026-12-08-promote-staging",
            "decision_revision": "sha256:abc123",
            "ratified_by": "owner",
            "ratified_at": "2026-12-08T16:00:00Z",
            "approval_assurance": "signed",
            "dependencies": [],
            "active": True,
            "reason": None,
            "action": "promote",
            "event_id": "amend-001-staging",
        },
        {
            "environment": "live",
            "label": "production",
            "version_digest": "sha256:a80e937767cc68ca1d115b4a46c9293b2862c1e25b302104c8896cec150e7ec6",
            "decision_ref": "decision-2026-12-08-promote-live",
            "decision_revision": "sha256:def456",
            "ratified_by": "owner",
            "ratified_at": "2026-12-08T17:00:00Z",
            "approval_assurance": "signed",
            "dependencies": [],
            "active": True,
            "reason": None,
            "action": "promote",
            "event_id": "amend-001-live",
        },
    ]
    response_multi = CliResult(
        argv=response.argv,
        returncode=response.returncode,
        stdout=json.dumps(payload),
        stderr=response.stderr,
    )

    runner = FakeSeifRunner({
        ("workspace", "describe", "--json", str(SUNFLOWER_WORKSPACE)): _workspace_describe_response(),
        ("artifact", "read", str(SUNFLOWER_ASSET_PATH), "--json"): response_multi,
    })

    project = Project.open(SUNFLOWER_WORKSPACE, runner=runner)
    result = project.inspect_asset(str(SUNFLOWER_ASSET_PATH))

    # Should pick the live/production label (first one matching criteria)
    assert result.effective is not None, "R2 RED: effective should be present for live/production"
    assert result.effective["environment"] == "live"
    assert result.effective["label"] == "production"
    assert result.effective["decision_ref"] == "decision-2026-12-08-promote-live"
    assert result.effective["active"] is True


# ============================================================================
# R3 — Observed não é sinônimo de leitura
# ============================================================================

def test_R3_observation_distinct_from_reading():
    """R3: Reading a record proves observation of that record only.

    It does NOT prove: service execution, context delivery, asset consumption,
    config activation, agent behavior.
    """
    runner = FakeSeifRunner({
        ("workspace", "describe", "--json", str(SUNFLOWER_WORKSPACE)): _workspace_describe_response(),
        ("artifact", "read", str(SUNFLOWER_ASSET_PATH), "--json"): _artifact_read_response(),
    })

    project = Project.open(SUNFLOWER_WORKSPACE, runner=runner)

    if not hasattr(project, "inspect_asset"):
        pytest.fail("R3 RED: Project.inspect_asset() method does not exist")

    result = project.inspect_asset(str(SUNFLOWER_ASSET_PATH))

    # Must have observed field that is distinct from runtime claims
    assert result.observed is not None, "R3 RED: observed missing from inspect_asset"

    observed = result.observed
    # Observed should contain record metadata, not runtime claims
    assert "record_read_at" in observed or "artifact_read" in observed, \
        "R3 RED: observed should contain record reading evidence"
    assert "service_execution" not in observed, "R3 RED: observed must not claim service execution"
    assert "context_delivery" not in observed, "R3 RED: observed must not claim context delivery"
    assert "asset_consumption" not in observed, "R3 RED: observed must not claim asset consumption"
    assert "config_activation" not in observed, "R3 RED: observed must not claim config activation"
    assert "agent_behavior" not in observed, "R3 RED: observed must not claim agent behavior"


# ============================================================================
# R4 — Consistência incorreta
# ============================================================================

def test_R4_is_consistent_negative_declared_effective_divergence():
    """R4: is_consistent() must return False when declared and effective diverge."""
    from langchain_seif.seif_editor import AssetInspection

    # Create inspection with diverging declared vs effective
    # Use version_digest which is the field checked by is_consistent()
    inspection = AssetInspection(
        reference="test-ref",
        declared={"asset_id": "test", "version_digest": "sha256:v1"},
        effective={"asset_id": "test", "version_digest": "sha256:v2"},  # Different version
        observed={"record_read_at": "2026-12-09T00:00:00Z"},
        provenance="artifact_read",
    )

    # Should be False due to version divergence
    assert inspection.is_consistent() is False, \
        "R4 RED: is_consistent() must be False when declared and effective diverge"


def test_R4_is_consistent_negative_observed_error():
    """R4: is_consistent() must return False when observed contains error."""
    from langchain_seif.seif_editor import AssetInspection

    inspection = AssetInspection(
        reference="test-ref",
        declared={"asset_id": "test"},
        effective={"asset_id": "test"},
        observed={"error": "artifact not found"},
        provenance="artifact_read",
    )

    assert inspection.is_consistent() is False, \
        "R4 RED: is_consistent() must be False when observed contains error"


def test_R4_is_consistent_negative_observation_absent():
    """R4: is_consistent() must return False when observation is absent."""
    from langchain_seif.seif_editor import AssetInspection

    inspection = AssetInspection(
        reference="test-ref",
        declared={"asset_id": "test"},
        effective={"asset_id": "test"},
        observed=None,  # Absent
        provenance="artifact_read",
    )

    assert inspection.is_consistent() is False, \
        "R4 RED: is_consistent() must be False when observation is absent"


def test_R4_is_consistent_negative_provenance_insufficient():
    """R4: is_consistent() must return False when provenance insufficient."""
    from langchain_seif.seif_editor import AssetInspection

    inspection = AssetInspection(
        reference="test-ref",
        declared={"asset_id": "test"},
        effective={"asset_id": "test"},
        observed={"record_read_at": "2026-12-09T00:00:00Z"},
        provenance="local_file_read",  # Not canonical artifact read
    )

    assert inspection.is_consistent() is False, \
        "R4 RED: is_consistent() must be False when provenance is not canonical"


def test_R4_is_consistent_negative_semantic_incompatibility():
    """R4: is_consistent() must return False when states semantically incompatible."""
    from langchain_seif.seif_editor import AssetInspection

    # Declared says skill, effective says context-policy (different kind)
    inspection = AssetInspection(
        reference="test-ref",
        declared={"asset_id": "test", "kind": "skill"},
        effective={"asset_id": "test", "kind": "context-policy"},
        observed={"record_read_at": "2026-12-09T00:00:00Z"},
        provenance="artifact_read",
    )

    assert inspection.is_consistent() is False, \
        "R4 RED: is_consistent() must be False when kinds differ"


def test_R4_is_consistent_positive_when_all_aligned():
    """R4: is_consistent() returns True only when all evidence aligns."""
    from langchain_seif.seif_editor import AssetInspection

    inspection = AssetInspection(
        reference="test-ref",
        declared={"asset_id": "test", "version_digest": "sha256:v1", "kind": "skill"},
        effective={"asset_id": "test", "version_digest": "sha256:v1", "kind": "skill"},
        observed={"record_read_at": "2026-12-09T00:00:00Z", "artifact_read": True},
        provenance="artifact_read",
    )

    # This should pass only if canonical comparison semantics exist
    result = inspection.is_consistent()
    assert result is True, "R4: is_consistent() should be True when all aligned"


# ============================================================================
# R5 — Isolamento de inspect_resource()
# ============================================================================

def test_R5_inspect_resource_rejects_other_workspace():
    """R5: inspect_asset must reject references from other workspaces.

    After rejection: no alternative read, no local declaration returned,
    no content disclosed, no second artifact read call.
    """
    other_workspace = Path("/tmp/other-workspace")
    other_asset = other_workspace / ".seif" / "assets" / "items" / "other.seif"

    runner = FakeSeifRunner({
        ("workspace", "describe", "--json", str(SUNFLOWER_WORKSPACE)): _workspace_describe_response(),
    })

    project = Project.open(SUNFLOWER_WORKSPACE, runner=runner)

    if not hasattr(project, "inspect_asset"):
        pytest.fail("R5 RED: Project.inspect_asset() method does not exist")

    # Should reject cross-workspace reference
    with pytest.raises((ValueError, SeifCommandError), match="workspace|scope|identity"):
        project.inspect_asset(str(other_asset))

    # Verify NO artifact read was attempted for the other workspace
    artifact_read_calls = [
        c for c in runner.calls
        if c[0][:3] == ["seif", "artifact", "read"]
    ]
    assert len(artifact_read_calls) == 0, \
        "R5 RED: No artifact read should be attempted for cross-workspace reference"


def test_R5_inspect_resource_validates_identity_before_access():
    """R5: Identity and scope validated BEFORE any artifact access."""
    runner = FakeSeifRunner({
        ("workspace", "describe", "--json", str(SUNFLOWER_WORKSPACE)): _workspace_describe_response(),
    })

    project = Project.open(SUNFLOWER_WORKSPACE, runner=runner)

    if not hasattr(project, "inspect_asset"):
        pytest.fail("R5 RED: Project.inspect_asset() method does not exist")

    # Reference with wrong workspace_id
    bad_ref = "context-resource/v0:ws_other:res_0123456789abcdef01234567"

    with pytest.raises((ValueError, SeifCommandError)):
        project.inspect_asset(bad_ref)

    # No artifact read should have been called
    artifact_read_calls = [
        c for c in runner.calls
        if c[0][:3] == ["seif", "artifact", "read"]
    ]
    assert len(artifact_read_calls) == 0, \
        "R5 RED: Identity validation must occur before any artifact read"


# ============================================================================
# R6 — Autoridade não é igualdade de workspace_id
# ============================================================================

def test_R6_authority_distinct_from_workspace_id_equality():
    """R6: Authority validation != workspace_id equality.

    Must differentiate: reference validation, workspace isolation,
    local admin inspection, governed observation, consumer disclosure.
    """
    runner = FakeSeifRunner({
        ("workspace", "describe", "--json", str(SUNFLOWER_WORKSPACE)): _workspace_describe_response(),
        ("artifact", "read", str(SUNFLOWER_ASSET_PATH), "--json"): _artifact_read_response(),
    })

    project = Project.open(SUNFLOWER_WORKSPACE, runner=runner)

    if not hasattr(project, "inspect_asset"):
        pytest.fail("R6 RED: Project.inspect_asset() method does not exist")

    # Local admin inspection should work within workspace
    result = project.inspect_asset(str(SUNFLOWER_ASSET_PATH))

    # Should have provenance indicating local admin inspection
    assert result.provenance in ("artifact_read", "local_admin"), \
        "R6 RED: Must distinguish inspection type"

    # The operation should be scoped to local admin, not universal disclosure
    assert not hasattr(result, "disclosure") or result.provenance != "universal", \
        "R6 RED: artifact read is not universal authorization interface"


# ============================================================================
# R7 — Referências incompatíveis
# ============================================================================

def test_R7_valid_context_resource_ref_accepted_by_both():
    """R7: Valid context-resource/v0 ref accepted by Go and Python parsers."""

    # Valid ref per Go parser: resource_id must have res_ prefix
    valid_ref = f"context-resource/v0:{WORKSPACE_ID}:res_0123456789abcdef01234567"

    # Python parser should accept
    result = parse_context_resource_ref(valid_ref)
    assert result.workspace_id == WORKSPACE_ID
    assert result.resource_id == "res_0123456789abcdef01234567"


def test_R7_invalid_context_resource_ref_rejected_by_both():
    """R7: Invalid ref (missing res_ prefix) rejected by both parsers."""
    # Invalid: resource_id without res_ prefix
    invalid_ref = f"context-resource/v0:{WORKSPACE_ID}:my-project"

    with pytest.raises(ValueError, match="res_|invalid"):
        parse_context_resource_ref(invalid_ref)


def test_R7_distinction_context_resource_vs_context_project():
    """R7: Distinguish context-resource/v0 from context-project/v0."""
    resource_ref = f"context-resource/v0:{WORKSPACE_ID}:res_0123456789abcdef01234567"
    project_ref = f"context-project/v0:{WORKSPACE_ID}:proj_sunflower"

    resource_parsed = parse_context_resource_ref(resource_ref)
    project_parsed = parse_context_project_ref(project_ref)

    # Dataclasses don't have "type" field; distinguish by class
    assert type(resource_parsed).__name__ == "ContextResourceRef"
    assert type(project_parsed).__name__ == "ContextProjectRef"
    assert resource_parsed.workspace_id == project_parsed.workspace_id


def test_R7_identity_preserved_serialization():
    """R7: Identity preserved during serialization roundtrip."""
    original = f"context-resource/v0:{WORKSPACE_ID}:res_0123456789abcdef01234567"
    parsed = parse_context_resource_ref(original)
    reformatted = format_context_resource_ref(parsed.workspace_id, parsed.resource_id)

    assert reformatted == original


def test_R7_parser_matches_go_split_behavior():
    """R7: Parser must match Go's Split behavior (split on ALL colons)."""
    # Go's strings.Split splits on ALL colons
    # Valid ref should have exactly one colon after prefix
    valid = "context-resource/v0:ws_123:res_abc"
    parsed = parse_context_resource_ref(valid)
    assert parsed.workspace_id == "ws_123"
    assert parsed.resource_id == "res_abc"

    # Multiple colons should be rejected (Go splits on all)
    invalid = "context-resource/v0:ws_123:res_abc:extra"
    with pytest.raises(ValueError):
        parse_context_resource_ref(invalid)


def test_R7_asset_ref_experimental_representation():
    """R7 converged: AssetRef is a thin adapter over canonical seif-asset:// (seif.object-ref.v1)."""
    from langchain_seif.seif_editor import AssetRef
    from langchain_seif.seif_editor.project import ASSET_REF_CONVERGENCE_DECISION_ID, ResourceRef

    assert ASSET_REF_CONVERGENCE_DECISION_ID == "c20-decision-2026-12-28-sweep-lote-1#14"
    asset_ref = AssetRef(
        asset_id="sunflower-observer",
        version_digest="sha256:a80e937767cc68ca1d115b4a46c9293b2862c1e25b302104c8896cec150e7ec6",
        workspace_id=WORKSPACE_ID,
    )

    assert asset_ref.asset_id == "sunflower-observer"
    assert asset_ref.version_digest.startswith("sha256:")
    assert asset_ref.workspace_id == WORKSPACE_ID
    assert str(asset_ref) == f"seif-asset://{WORKSPACE_ID}/sunflower-observer"
    assert asset_ref.canonical_uri == str(asset_ref)
    resource_ref = asset_ref.to_resource_ref()
    assert resource_ref == ResourceRef(
        workspace_id=WORKSPACE_ID,
        resource_id="sunflower-observer",
        kind="asset",
    )
    assert AssetRef.from_resource_ref(resource_ref, version_digest=asset_ref.version_digest) == asset_ref


# ============================================================================
# R8 — Identidade fictícia
# ============================================================================

def test_R8_open_instance_preserves_unknown_without_sovereign_identity():
    """R8: Project.open_instance must not fabricate workspace_id.

    Current code: `workspace_id = spec.get("workspace_id") or f"ws_{target.name}"`
    This assigns fake identity to manifest without sovereign resolution.
    """
    runner = FakeSeifRunner({
        ("workspace", "describe", "--json", str(SUNFLOWER_WORKSPACE)): _workspace_describe_response(),
    })

    project = Project.open(SUNFLOWER_WORKSPACE, runner=runner)

    if not hasattr(project, "open_instance"):
        pytest.fail("R8 RED: Project.open_instance() method does not exist")

    # Try to open instance without resolved identity (pass path to dir without seif-project.json)
    with pytest.raises((ValueError, SeifCommandError, TypeError), match="identity|sovereign|resolved|UNKNOWN|seif-project.json not found"):
        project.open_instance("/tmp/nonexistent")

    # If it returns, workspace_id must be UNKNOWN or rejected
    # (depending on chosen correction: preserve UNKNOWN, reject, or resolve via proprietor)


def test_R8_open_instance_requires_seif_project_json():
    """R8: open_instance requires seif-project.json with workspace_id."""
    import tempfile
    import json

    runner = FakeSeifRunner({
        ("workspace", "describe", "--json", str(SUNFLOWER_WORKSPACE)): _workspace_describe_response(),
    })

    project = Project.open(SUNFLOWER_WORKSPACE, runner=runner)

    # Create temp dir with seif-project.json but no workspace_id
    with tempfile.TemporaryDirectory() as tmpdir:
        spec_path = Path(tmpdir) / "seif-project.json"
        spec_path.write_text(json.dumps({"project": {"name": "test"}}))

        with pytest.raises(ValueError, match="sovereign workspace_id|fabricated identities"):
            project.open_instance(tmpdir)


# ============================================================================
# R9 — Respostas inválidas e inventário incompleto
# ============================================================================

def test_R9_json_malformed_handled():
    """R9: Malformed JSON from CLI must raise, not return empty."""
    bad_response = CliResult(
        argv=("seif", "artifact", "read", "x", "--json"),
        returncode=0,
        stdout="{not valid json",
        stderr="",
    )

    runner = FakeSeifRunner({
        ("workspace", "describe", "--json", str(SUNFLOWER_WORKSPACE)): _workspace_describe_response(),
        ("artifact", "read", str(SUNFLOWER_ASSET_PATH), "--json"): bad_response,
    })

    project = Project.open(SUNFLOWER_WORKSPACE, runner=runner)

    if not hasattr(project, "resolve_asset"):
        pytest.fail("R9 RED: Project.resolve_asset() method does not exist")

    with pytest.raises(SeifCommandError, match="JSON|valid"):
        project.resolve_asset(str(SUNFLOWER_ASSET_PATH))


def test_R9_asset_field_missing_in_record_with_replay():
    """R9: Missing asset field in record that should have replay must raise."""
    response = _artifact_read_response()
    payload = json.loads(response.stdout)
    del payload["asset"]  # Remove governed view
    bad_response = CliResult(
        argv=response.argv,
        returncode=response.returncode,
        stdout=json.dumps(payload),
        stderr=response.stderr,
    )

    runner = FakeSeifRunner({
        ("workspace", "describe", "--json", str(SUNFLOWER_WORKSPACE)): _workspace_describe_response(),
        ("artifact", "read", str(SUNFLOWER_ASSET_PATH), "--json"): bad_response,
    })

    project = Project.open(SUNFLOWER_WORKSPACE, runner=runner)

    if not hasattr(project, "resolve_asset"):
        pytest.fail("R9 RED: Project.resolve_asset() method does not exist")

    with pytest.raises((SeifCommandError, ValueError), match="asset|governed|replay|missing"):
        project.resolve_asset(str(SUNFLOWER_ASSET_PATH))


def test_R9_envelope_invalid_handled():
    """R9: Invalid envelope must raise, not return empty result."""
    bad_response = CliResult(
        argv=("seif", "artifact", "read", "x", "--json"),
        returncode=0,
        stdout=json.dumps({"frontmatter": {}, "body": "not an object"}),
        stderr="",
    )

    runner = FakeSeifRunner({
        ("workspace", "describe", "--json", str(SUNFLOWER_WORKSPACE)): _workspace_describe_response(),
        ("artifact", "read", str(SUNFLOWER_ASSET_PATH), "--json"): bad_response,
    })

    project = Project.open(SUNFLOWER_WORKSPACE, runner=runner)

    if not hasattr(project, "resolve_asset"):
        pytest.fail("R9 RED: Project.resolve_asset() method does not exist")

    with pytest.raises((SeifCommandError, ValueError)):
        project.resolve_asset(str(SUNFLOWER_ASSET_PATH))


def test_R9_asset_nonexistent_handled():
    """R9: Nonexistent asset must raise, not return empty list.

    The validation rejects paths outside workspace scope before CLI call.
    """
    runner = FakeSeifRunner({
        ("workspace", "describe", "--json", str(SUNFLOWER_WORKSPACE)): _workspace_describe_response(),
    })

    project = Project.open(SUNFLOWER_WORKSPACE, runner=runner)

    if not hasattr(project, "resolve_asset"):
        pytest.fail("R9 RED: Project.resolve_asset() method does not exist")

    # Path outside workspace scope is rejected by validation
    with pytest.raises(SeifCommandError, match="outside workspace scope|not in.*assets/items"):
        project.resolve_asset("missing.seif")


def test_R9_list_assets_unsupported():
    """R9: list_assets must raise NotImplementedError (no seif asset list verb)."""
    runner = FakeSeifRunner({
        ("workspace", "describe", "--json", str(SUNFLOWER_WORKSPACE)): _workspace_describe_response(),
    })

    project = Project.open(SUNFLOWER_WORKSPACE, runner=runner)

    if not hasattr(project, "list_assets"):
        pytest.fail("R9 RED: Project.list_assets() method does not exist")

    with pytest.raises(NotImplementedError, match="asset list|no.*verb|unsupported"):
        project.list_assets()


def test_R9_assets_enumeration_via_resources():
    """R9: Use ProjectResources.assets() for filesystem-based enumeration."""
    runner = FakeSeifRunner({
        ("workspace", "describe", "--json", str(SUNFLOWER_WORKSPACE)): _workspace_describe_response(),
        ("artifact", "read", str(SUNFLOWER_ASSET_PATH), "--json"): _artifact_read_response(),
    })

    project = Project.open(SUNFLOWER_WORKSPACE, runner=runner)

    # Use ProjectResources for enumeration
    resources = project.resources
    assets = resources.assets()

    # Should find at least the sunflower-observer asset
    asset_refs = [r for r in assets if r.kind == "asset"]
    assert len(asset_refs) >= 1, "Should find at least one asset"
    assert any(r.resource_id == "sunflower-observer" for r in asset_refs)


# ============================================================================
# INTEGRATION TEST WITH REAL CLI (optional, marked)
# ============================================================================

@pytest.mark.integration
def test_integration_real_sunflower_asset_vertical_slice():
    """Full vertical slice with real Sunflower workspace and CLI."""
    if REAL_SUNFLOWER_WORKSPACE is None or not _real_seif_cli_available():
        pytest.skip("real seif CLI executable or SEIF_SUNFLOWER_WORKSPACE is not configured")

    # Open project with real CLI
    project = Project.open(SUNFLOWER_WORKSPACE)

    # Resolve resource via canonical artifact read
    if not hasattr(project, "resolve_asset"):
        pytest.fail("resolve_asset not implemented")

    result = project.resolve_asset(str(SUNFLOWER_ASSET_PATH))

    # Verify canonical contract
    assert "frontmatter" in result
    assert "body" in result
    assert "asset" in result

    asset = result["asset"]
    assert asset["asset_id"] == "sunflower-observer"
    assert asset["workspace_id"] == WORKSPACE_ID
    assert asset["protocol"] == "SEIF-SKILL-v1"
    assert asset["revision"] == 1
    assert "labels" in asset

    # Inspect resource
    if not hasattr(project, "inspect_asset"):
        pytest.fail("inspect_asset not implemented")

    inspection = project.inspect_asset(str(SUNFLOWER_ASSET_PATH))
    # AssetInspection is a dataclass, access fields directly
    assert inspection.declared is not None
    assert inspection.observed is not None
    assert inspection.provenance == "artifact_read"

    # For sunflower-observer, there are no labels, so effective should be None
    assert inspection.effective is None, f"Expected effective=None for sunflower-observer (no labels), got {inspection.effective}"

    # Verify no mutation occurred (compare store before/after)
    # This would require store snapshots; documented as requirement


# ============================================================================
# EDITOR PARITY (Partial - requires Editor API)
# ============================================================================

@pytest.mark.skip(reason="Editor API not yet integrated - NOT_PROVEN")
def test_editor_parity_semantic_equivalence():
    """Verify semantic equivalence between CLI, SDK, and Editor (when available).

    Compares:
    1. Canonical artifact read response
    2. Python SDK representation
    3. Editor API response (if available)
    4. Visual Inspector (manual)
    """
    runner = FakeSeifRunner({
        ("seif", "workspace", "describe", "--json", str(SUNFLOWER_WORKSPACE.resolve())): _workspace_describe_response(),
        ("seif", "artifact", "read", str(SUNFLOWER_ASSET_PATH.resolve()), "--json"): _artifact_read_response(),
    })

    project = Project.open(SUNFLOWER_WORKSPACE, runner=runner)

    if not hasattr(project, "resolve_asset"):
        pytest.fail("resolve_asset not implemented")

    sdk_result = project.resolve_asset(str(SUNFLOWER_ASSET_PATH))

    # Canonical fields to compare
    canonical_fields = [
        "asset_id", "workspace_id", "protocol", "revision",
        "latest", "versions", "labels", "history"
    ]

    for field in canonical_fields:
        assert field in sdk_result["asset"], f"SDK missing canonical field: {field}"

    # Editor API comparison would go here when available
    # For now, this test is skipped as NOT_PROVEN
    pytest.skip("Editor API not integrated - NOT_PROVEN")


# ============================================================================
# GO/PYTHON PARSER CONFORMANCE (cross-language)
# ============================================================================

def test_go_python_parser_conformance():
    """Verify Go and Python parsers accept/reject the same inputs."""
    # Valid reference (Go parser accepts)
    valid = "context-resource/v0:ws_123:res_abc123"
    py_parsed = parse_context_resource_ref(valid)
    assert py_parsed.workspace_id == "ws_123"
    assert py_parsed.resource_id == "res_abc123"

    # Invalid reference (missing res_ prefix) - both should reject
    invalid = "context-resource/v0:ws_123:my-project"
    with pytest.raises(ValueError):
        parse_context_resource_ref(invalid)

    # Context project ref
    proj_ref = "context-project/v0:ws_123:proj_test"
    py_proj = parse_context_project_ref(proj_ref)
    assert py_proj.workspace_id == "ws_123"
    assert py_proj.project_id == "proj_test"


# ============================================================================
# EVIDENCE OF NO MUTATION
# ============================================================================

def test_no_mutation_during_inspection():
    """Verify inspection does not mutate the governed store.

    In synthetic mode (when SEIF_SUNFLOWER_WORKSPACE/SEIF_CLI_BINARY are unset),
    this verifies that Project.inspect_asset() does not write to .seif/assets/items/
    or .seif/modules/decisions/.
    """
    import hashlib

    # Capture digests before
    before_digests = {}
    items_dir = SUNFLOWER_WORKSPACE / ".seif" / "assets" / "items"
    for f in items_dir.glob("*.seif"):
        before_digests[f"items/{f.name}"] = hashlib.sha256(f.read_bytes()).hexdigest()

    # Also check decisions
    decisions_dir = SUNFLOWER_WORKSPACE / ".seif" / "modules" / "decisions"
    for f in decisions_dir.glob("*.seif"):
        before_digests[f"decisions/{f.name}"] = hashlib.sha256(f.read_bytes()).hexdigest()

    assert any(k.startswith("items/") for k in before_digests), "Expected at least one asset file to hash"
    assert any(k.startswith("decisions/") for k in before_digests), "Expected at least one decision file to hash"

    # Run inspection (uses real CLI only when explicitly configured)
    if REAL_SUNFLOWER_WORKSPACE is not None and _real_seif_cli_available():
        project = Project.open(SUNFLOWER_WORKSPACE)
    else:
        runner = FakeSeifRunner({
            ("workspace", "describe", "--json", str(SUNFLOWER_WORKSPACE)): _workspace_describe_response(),
            ("artifact", "read", str(SUNFLOWER_ASSET_PATH), "--json"): _artifact_read_response(),
        })
        project = Project.open(SUNFLOWER_WORKSPACE, runner=runner)
    project.inspect_asset(str(SUNFLOWER_ASSET_PATH))

    # Capture digests after
    after_digests = {}
    for f in items_dir.glob("*.seif"):
        after_digests[f"items/{f.name}"] = hashlib.sha256(f.read_bytes()).hexdigest()
    for f in decisions_dir.glob("*.seif"):
        after_digests[f"decisions/{f.name}"] = hashlib.sha256(f.read_bytes()).hexdigest()

    # Compare
    assert before_digests == after_digests, "Governed store mutated during inspection"


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
