"""Unit, CLI-contract, and schema tests for ``seif_editor`` Role, Team, and Remote (L18 / F10-045)."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from langchain_seif.framework_assets import CandidatoInvalido, ler_candidato
from langchain_seif.seif_editor import (
    FlowBinding,
    MissingCliVerbError,
    Remote,
    RemoteEntry,
    RemoteResolution,
    Role,
    SeifCommandError,
    SeifEditorError,
    Team,
    UnknownToolError,
)
from langchain_seif.seif_editor._cli import CliResult


class _FakeRunner:
    def __init__(self, responses: dict[tuple[str, ...], str] | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.responses = responses or {}

    def run(
        self,
        args: list[str],
        *,
        cwd: Path | None = None,
        check: bool = True,
        timeout_s: float = 15.0,
        env_extra: dict[str, str] | None = None,
    ) -> CliResult:
        self.calls.append({"args": list(args), "cwd": cwd, "check": check, "env_extra": env_extra})
        key = tuple(args)
        stdout = self.responses.get(key, "{}")
        return CliResult(argv=("seif", *args), returncode=0, stdout=stdout, stderr="")


def _layer2_schema_path() -> Path | None:
    candidates = (
        Path("/workspace/.codex-work/c19-pe-contracts/seif-protocol/spec/core/schemas/seif.layer2.declaration.v0.schema.json"),
        Path("/workspace/seif-protocol/spec/core/schemas/seif.layer2.declaration.v0.schema.json"),
    )
    return next((p for p in candidates if p.exists()), None)


def test_role_validation_and_unknown_tool_blocking():
    role = Role(
        id="editor-impl",
        description="Implements bounded Editor slices",
        prompt_id="prompt-editor-impl",
        skills=("seif-executor", "seif-executor"),
        tools=("tool:fs.read", "tool:fs.write"),
        capabilities_requested=("workspace:read",),
        onboarding_profile="standard",
    )
    assert role.skills == ("seif-executor",)
    assert role.tools == ("tool:fs.read", "tool:fs.write")
    assert role.to_layer2_dict() == {
        "id": "editor-impl",
        "description": "Implements bounded Editor slices",
        "prompt_id": "prompt-editor-impl",
        "skills": ["seif-executor"],
    }

    role.validate_tools({"tool:fs.read", "tool:fs.write", "tool:shell.read"})
    with pytest.raises(UnknownToolError, match="tool:fs.write"):
        role.validate_tools({"tool:fs.read"})

    with pytest.raises(ValidationError):
        Role(id="bad id with spaces", prompt_id="p")

    with pytest.raises(ValidationError):
        Role(id="ok", prompt_id="p", description="token sk-1234567890abcdef")

    with pytest.raises(ValidationError):
        Role(id="ok", prompt_id="p", extra_field="forbidden")  # type: ignore[call-arg]

    role_receipt = {
        "action": "apply_role",
        "role_id": "editor-impl",
        "charter_id": "ch-root",
        "applied": True,
        "roles_sha256": "sha256:abc",
    }
    apply_runner = _FakeRunner(
        {
            ("role", "propose", "editor-impl", "--charter", "ch-root", "--capabilities", "tool:shell.read", "--json", "--apply"): json.dumps(role_receipt),
        }
    )
    applied = role.apply(charter="ch-root", capabilities=("tool:shell.read",), runner=apply_runner)
    assert applied == role_receipt
    assert apply_runner.calls[0]["args"] == [
        "role",
        "propose",
        "editor-impl",
        "--charter",
        "ch-root",
        "--capabilities",
        "tool:shell.read",
        "--json",
        "--apply",
    ]

    calls_before = len(apply_runner.calls)
    with pytest.raises(ValueError, match="charter"):
        role.apply(charter="BAD CHARTER", capabilities=("tool:shell.read",), runner=apply_runner)
    with pytest.raises(ValueError, match="capabilities"):
        Role(id="empty-cap", prompt_id="p").apply(charter="ch-root", runner=apply_runner)
    with pytest.raises(ValueError, match="classification"):
        role.apply(charter="ch-root", capabilities=("tool:shell.read",), classification="bad cls!", runner=apply_runner)
    with pytest.raises(ValueError, match="executor_id"):
        role.apply(charter="ch-root", capabilities=("tool:shell.read",), executor_id="bad id", runner=apply_runner)
    assert len(apply_runner.calls) == calls_before

    prop_receipt = {"action": "propose_role", "role_id": "editor-impl", "charter_id": "ch-root", "applied": False}
    prop_runner = _FakeRunner(
        {("role", "propose", "editor-impl", "--charter", "ch-root", "--capabilities", "tool:shell.read", "--json"): json.dumps(prop_receipt)}
    )
    assert role.apply(charter="ch-root", capabilities=("tool:shell.read",), apply_changes=False, runner=prop_runner) == prop_receipt

    wrong_role_runner = _FakeRunner(
        {("role", "propose", "editor-impl", "--charter", "ch-root", "--capabilities", "tool:shell.read", "--json", "--apply"): json.dumps({"role_id": "other", "charter_id": "ch-root"})}
    )
    with pytest.raises(SeifCommandError):
        role.apply(charter="ch-root", capabilities=("tool:shell.read",), runner=wrong_role_runner)

    non_obj_runner = _FakeRunner(
        {("role", "propose", "editor-impl", "--charter", "ch-root", "--capabilities", "tool:shell.read", "--json", "--apply"): json.dumps(["not", "an", "object"])}
    )
    with pytest.raises(SeifCommandError):
        role.apply(charter="ch-root", capabilities=("tool:shell.read",), runner=non_obj_runner)

    # Malformed role payload rejected
    bad_runner = _FakeRunner({("role", "governance", "--json"): json.dumps({"role": "other", "rules": ["x"]})})
    with pytest.raises(SeifCommandError):
        Role.governance_rules(runner=bad_runner)


def test_role_governance_rules_uses_official_cli_verb():
    payload = {
        "role": "governance",
        "rules": ["Write to .seif/ only through seif gov."],
        "evidence_hierarchy": ["PIR"],
        "checklist": ["Ground first."],
        "references": ["seif doctor"],
    }
    runner = _FakeRunner({("role", "governance", "--json"): json.dumps(payload)})
    result = Role.governance_rules(runner=runner)
    assert result == payload
    assert runner.calls == [{"args": ["role", "governance", "--json"], "cwd": None, "check": True, "env_extra": None}]


def test_team_flows_and_tool_authorization_enforcement():
    planner = Role(id="planner", prompt_id="p-plan", tools=("tool:ctx.read",))
    worker = Role(id="worker", prompt_id="p-work", tools=("tool:fs.write",))
    team = Team(
        id="editor-team",
        description="Editor delivery team",
        roles=(planner, worker),
        flows=(
            FlowBinding(id="plan-step", role_id="planner", action="tool:ctx.read", requires_approval=False),
            FlowBinding(id="apply-step", role_id="worker", action="tool:fs.write", requires_approval=True),
        ),
        remotes=("origin",),
    )

    team.validate_tools({"tool:ctx.read", "tool:fs.write"})
    with pytest.raises(UnknownToolError, match="tool:fs.write"):
        team.validate_tools({"tool:ctx.read"})

    # Flow referencing undeclared role fails closed
    with pytest.raises(ValidationError, match="undeclared role"):
        Team(
            id="bad-team",
            roles=(planner,),
            flows=(FlowBinding(id="step", role_id="ghost", action="tool:ctx.read"),),
        )

    # Flow referencing tool not declared on the role fails closed
    with pytest.raises(ValidationError, match="not declared on role"):
        Team(
            id="bad-flow-tool",
            roles=(planner,),
            flows=(FlowBinding(id="step", role_id="planner", action="tool:fs.write"),),
        )

    # Duplicate flow IDs rejected
    with pytest.raises(ValidationError, match="duplicate flow"):
        Team(
            id="dup-flow-team",
            roles=(planner,),
            flows=(
                FlowBinding(id="step-1", role_id="planner", action="tool:ctx.read"),
                FlowBinding(id="step-1", role_id="planner", action="tool:ctx.read"),
            ),
        )

    # FlowBinding rejects invalid identifiers and secrets
    with pytest.raises(ValidationError):
        FlowBinding(id="bad id", role_id="planner", action="tool:ctx.read")

    # Duplicate role IDs rejected
    with pytest.raises(ValidationError, match="duplicate role"):
        Team(id="dup-team", roles=(planner, planner))

    # Remote name with URL or secret rejected
    with pytest.raises(ValidationError):
        Team(id="bad-remote", roles=(planner,), remotes=("https://user:pass@example.test",))

    team_receipt = {
        "action": "create_team",
        "team_id": "editor-team",
        "charter_id": "ch-root",
        "applied": True,
        "formation_sha256": "sha256:def",
    }
    team_runner = _FakeRunner(
        {
            (
                "squad",
                "create",
                "editor-team",
                "--charter",
                "ch-root",
                "--objective-file",
                "briefs/team.md",
                "--json",
                "--roles",
                "planner,worker",
            ): json.dumps(team_receipt),
        }
    )
    created = team.apply(charter="ch-root", objective_file="briefs/team.md", runner=team_runner)
    assert created == team_receipt
    team_calls_before = len(team_runner.calls)
    for bad_obj in ("../escape.md", "/abs/path.md", "a\\b.md", "C:file.md", ""):
        with pytest.raises(ValueError, match="objective_file"):
            team.apply(charter="ch-root", objective_file=bad_obj, runner=team_runner)
    for bad_kw in (
        {"max_members": True},
        {"max_members": 0},
        {"max_members": 257},
        {"budget": 0},
        {"budget": 10_000_001},
        {"ttl_seconds": 0},
        {"ttl_seconds": 31 * 24 * 3600},
    ):
        with pytest.raises(ValueError):
            team.apply(charter="ch-root", objective_file="briefs/team.md", runner=team_runner, **bad_kw)
    assert len(team_runner.calls) == team_calls_before

    prop_team_receipt = {"action": "propose_team", "team_id": "editor-team", "charter_id": "ch-root", "applied": False}
    prop_team_runner = _FakeRunner(
        {
            (
                "squad",
                "propose",
                "editor-team",
                "--charter",
                "ch-root",
                "--objective-file",
                "briefs/team.md",
                "--json",
                "--preset",
                "p1",
                "--executor-id",
                "coord-a",
                "--caller-role",
                "coordinator",
            ): json.dumps(prop_team_receipt),
        }
    )
    assert (
        team.apply(
            charter="ch-root",
            objective_file="briefs/team.md",
            preset="p1",
            apply_changes=False,
            executor_id="coord-a",
            caller_role="coordinator",
            runner=prop_team_runner,
        )
        == prop_team_receipt
    )

    bad_team_resp = _FakeRunner(
        {
            ("squad", "create", "editor-team", "--charter", "ch-root", "--objective-file", "briefs/team.md", "--json", "--roles", "planner,worker"): json.dumps({"team_id": "other", "charter_id": "ch-root"}),
        }
    )
    with pytest.raises(SeifCommandError):
        team.apply(charter="ch-root", objective_file="briefs/team.md", runner=bad_team_resp)


def test_team_exports_layer2_candidate_and_refuses_dot_seif_write(tmp_path: Path):
    prompt = "Execute only authorized operations."
    pin = "sha256:" + hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    role = Role(id="editor-executor", description="Executor", prompt_id="exec-prompt", skills=("approved-skill",))
    team = Team(id="editor-product", description="Product team", roles=(role,))

    candidate = team.to_layer2_candidate(
        prompts={"exec-prompt": prompt},
        skills={"approved-skill": {"production_label": "production", "version_digest": pin}},
        source_revision="rev-l18",
    )
    assert candidate["schema"] == "seif.layer2.declaration.v0"
    assert candidate["roles"][0]["prompt"]["digest"] == pin

    schema_path = _layer2_schema_path()
    if schema_path is not None:
        jsonschema = pytest.importorskip("jsonschema")
        jsonschema.Draft202012Validator(json.loads(schema_path.read_text(encoding="utf-8"))).validate(candidate)

    # Refuses non-production skill
    with pytest.raises(CandidatoInvalido, match="label production"):
        team.to_layer2_candidate(
            prompts={"exec-prompt": prompt},
            skills={"approved-skill": {"production_label": "candidate", "version_digest": pin}},
            source_revision="rev-l18",
        )

    # Refuses writing inside .seif/ directly (including uppercase .SEIF/ on case-insensitive FS)
    seif_dir = tmp_path / ".seif"
    seif_dir.mkdir()
    for bad_dest in (seif_dir / "layer2.json", tmp_path / ".SEIF" / "layer2.json"):
        with pytest.raises(SeifEditorError, match=r"\.seif"):
            team.write_layer2_candidate(
                bad_dest,
                prompts={"exec-prompt": prompt},
                skills={"approved-skill": {"production_label": "production", "version_digest": pin}},
                source_revision="rev-l18",
            )

    # Refuses writing via symlink targeting .seif/ and direct symlink leaf
    link = tmp_path / "sneaky-link"
    link.symlink_to(seif_dir)
    with pytest.raises(SeifEditorError, match=r"\.seif"):
        team.write_layer2_candidate(
            link / "layer2.json",
            prompts={"exec-prompt": prompt},
            skills={"approved-skill": {"production_label": "production", "version_digest": pin}},
            source_revision="rev-l18",
        )
    leaf_target = tmp_path / "real.json"
    leaf_link = tmp_path / "leaf-link.json"
    leaf_link.symlink_to(leaf_target)
    with pytest.raises(SeifEditorError, match="symlink"):
        team.write_layer2_candidate(
            leaf_link,
            prompts={"exec-prompt": prompt},
            skills={"approved-skill": {"production_label": "production", "version_digest": pin}},
            source_revision="rev-l18",
        )

    # Rejects Layer 2 upper bound overflow on source_revision
    with pytest.raises(ValueError, match="200"):
        team.to_layer2_candidate(
            prompts={"exec-prompt": prompt},
            skills={"approved-skill": {"production_label": "production", "version_digest": pin}},
            source_revision="r" * 201,
        )

    # Writes outside .seif/ and round-trips through ler_candidato
    out_path = tmp_path / "exports" / "layer2.json"
    written = team.write_layer2_candidate(
        out_path,
        prompts={"exec-prompt": prompt},
        skills={"approved-skill": {"production_label": "production", "version_digest": pin}},
        source_revision="rev-l18",
    )
    assert ler_candidato(out_path) == written


def test_remote_validation_and_official_cli_contract():
    # Rejects embedded credentials in URL, query secrets, invalid ports, and unpadded token_file
    with pytest.raises(ValidationError, match="credentials"):
        Remote(name="prod", url="https://user:secret@engine.example")

    with pytest.raises(ValidationError, match="segredo"):
        Remote(name="prod", url="https://engine.example?token=sk-1234567890abcdef")

    for bad_url in ("https://engine.example:99999", "https://engine.example:abc"):
        with pytest.raises(ValidationError, match="porta"):
            Remote(name="prod", url=bad_url)

    with pytest.raises(ValidationError, match="token_file"):
        Remote(name="prod", url="https://engine.example", token_file=" /tmp/tok ")

    # Rejects plain http:// unless allow_http=True
    with pytest.raises(ValidationError, match="allow_http"):
        Remote(name="local", url="http://127.0.0.1:7331")

    remote = Remote(
        name="local",
        url="http://127.0.0.1:7331",
        scope="workspace",
        allow_http=True,
        token_file="/tmp/token-ref",
    )
    runner = _FakeRunner(
        {
            ("remote", "add", "local", "http://127.0.0.1:7331", "--workspace", "--allow-http", "--token-file", "/tmp/token-ref", "--json"): json.dumps(
                {"action": "add", "name": "local", "url": "http://127.0.0.1:7331", "scope": "workspace", "token_file": "/tmp/token-ref"}
            ),
            ("remote", "list", "--json"): json.dumps(
                {
                    "default": "local",
                    "entries": [
                        {
                            "name": "local",
                            "url": "http://127.0.0.1:7331",
                            "token_file": "/tmp/token-ref",
                            "scope": "workspace",
                            "is_default": True,
                        }
                    ],
                }
            ),
            ("remote", "get-default", "--json"): json.dumps(
                {"url": "http://127.0.0.1:7331", "source": "default", "name": "local"}
            ),
            ("remote", "set-default", "local", "--workspace", "--json"): json.dumps(
                {"action": "set-default", "name": "local", "scope": "workspace"}
            ),
            ("remote", "rename", "local", "dev", "--workspace", "--json"): json.dumps(
                {"action": "rename", "old": "local", "new": "dev", "scope": "workspace"}
            ),
            ("remote", "remove", "dev", "--workspace", "--json"): json.dumps(
                {"action": "remove", "name": "dev", "scope": "workspace"}
            ),
        }
    )

    added = remote.add(runner=runner)
    assert added["action"] == "add"
    entries = Remote.list(runner=runner)
    assert entries == [
        RemoteEntry(
            name="local",
            url="http://127.0.0.1:7331",
            scope="workspace",
            is_default=True,
            token_file="/tmp/token-ref",
        )
    ]
    resolved = Remote.get_default(runner=runner)
    assert resolved == RemoteResolution(url="http://127.0.0.1:7331", source="default", name="local")
    get_default_call = next(c for c in runner.calls if c["args"][:2] == ["remote", "get-default"])
    assert get_default_call["env_extra"] == {"SEIF_ENGINE_URL": ""}
    assert remote.set_default(runner=runner)["action"] == "set-default"
    renamed = remote.rename("dev", runner=runner)
    assert renamed["new"] == "dev"
    dev_remote = Remote(name="dev", url="http://127.0.0.1:7331", scope="workspace", allow_http=True)
    assert dev_remote.remove(runner=runner)["action"] == "remove"

    # Malformed list/get-default/mutating responses fail closed
    bad_runner = _FakeRunner(
        {
            ("remote", "list", "--json"): json.dumps({"entries": "not-a-list"}),
            ("remote", "get-default", "--json"): json.dumps({"url": "", "source": "builtin"}),
            ("remote", "add", "local", "http://127.0.0.1:7331", "--workspace", "--allow-http", "--token-file", "/tmp/token-ref", "--json"): json.dumps({"action": "wrong"}),
        }
    )
    with pytest.raises(SeifCommandError, match="entries"):
        Remote.list(runner=bad_runner)
    with pytest.raises(SeifCommandError):
        Remote.get_default(runner=bad_runner)
    with pytest.raises(SeifCommandError):
        remote.add(runner=bad_runner)

    bad_type_runner = _FakeRunner(
        {
            ("remote", "list", "--json"): json.dumps(
                {"entries": [{"name": None, "url": "https://a.test", "scope": "sovereign", "is_default": "false"}]}
            )
        }
    )
    with pytest.raises(SeifCommandError, match="tipo inválido"):
        Remote.list(runner=bad_type_runner)


@pytest.mark.seif
def test_remote_and_role_real_cli_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    seif_bin = shutil.which("seif")
    if not seif_bin:
        pytest.skip("seif binary not on PATH")
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    seif_home = fake_home / ".seif"
    seif_home.mkdir()
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("SEIF_HOME", str(seif_home))
    for key in ("SEIF_DIR", "SEIF_WORKSPACE_ROOT", "SEIF_ENGINE_URL"):
        monkeypatch.delenv(key, raising=False)

    gov_rules = Role.governance_rules(cwd=work_dir)
    assert gov_rules["role"] == "governance"
    assert isinstance(gov_rules["rules"], list) and gov_rules["rules"]

    assert Remote.list(cwd=work_dir) == []
    assert Remote.get_default(cwd=work_dir).source == "builtin"
    remote = Remote(name="test-local", url="http://127.0.0.1:17331", scope="sovereign", allow_http=True)
    remote.add(cwd=work_dir)
    entries = Remote.list(cwd=work_dir)
    assert entries == [
        RemoteEntry(name="test-local", url="http://127.0.0.1:17331", scope="sovereign", is_default=False, token_file=None)
    ]
    resolved = Remote.get_default(cwd=work_dir)
    assert resolved == RemoteResolution(url="http://127.0.0.1:17331", source="first", name="test-local")
    remote.set_default(cwd=work_dir)
    resolved_default = Remote.get_default(cwd=work_dir)
    assert resolved_default == RemoteResolution(url="http://127.0.0.1:17331", source="default", name="test-local")
    # Explicit SEIF_ENGINE_URL in caller env must take precedence
    monkeypatch.setenv("SEIF_ENGINE_URL", "https://override.example")
    resolved_env = Remote.get_default(cwd=work_dir)
    assert resolved_env == RemoteResolution(url="https://override.example", source="env", name=None)
    monkeypatch.delenv("SEIF_ENGINE_URL", raising=False)
    remote.rename("test-renamed", cwd=work_dir)
    renamed = Remote(name="test-renamed", url="http://127.0.0.1:17331", scope="sovereign", allow_http=True)
    renamed.remove(cwd=work_dir)
    assert Remote.list(cwd=work_dir) == []
